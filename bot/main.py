"""Main Discord bot class and startup routine for the AIUB Student Bot."""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from bot.branding import AIUB_LOGO_PATH, set_runtime_logo_url
from bot.config import Settings, load_settings
from bot.services.aiub_knowledge import AIUBKnowledgeService
from bot.services.aiub_scraper import AIUBNoticeScraper
from bot.services.crypto import RecordCrypto
from bot.services.database import Database
from bot.services.email_sender import EmailSender
from bot.services.gemini_service import GeminiService, QuotaExhaustedError
from bot.services.owner_notifier import OwnerNotifier
from bot.services.verify_portal import VerificationPortalServer

logger = logging.getLogger(__name__)

COGS = (
    "bot.cogs.help",
    "bot.cogs.ai_tutor",
    "bot.cogs.email_helper",
    "bot.cogs.notices",
    "bot.cogs.student_records",
    "bot.cogs.exam_seats",
    "bot.cogs.chat",
    "bot.cogs.voice",
    "bot.cogs.verification",
    "bot.cogs.courses",
    "bot.cogs.memory",
)


class AIUBStudentBot(commands.Bot):
    """Modular slash-command, DM/chat, and voice-enabled Discord bot for AIUB students."""

    def __init__(
        self,
        settings: Settings,
        *,
        enable_message_content: bool = True,
        enable_members: bool = True,
    ) -> None:
        intents = discord.Intents.default()
        intents.voice_states = True
        intents.members = enable_members
        intents.message_content = enable_message_content
        super().__init__(command_prefix="!", intents=intents)

        self.settings = settings
        self.crypto = RecordCrypto(settings.encryption_key, settings.id_hash_secret)
        self.db = Database(settings.database_path, self.crypto)
        self.scraper = AIUBNoticeScraper(settings.aiub_notices_url)
        self.knowledge = AIUBKnowledgeService(self.db)
        self.gemini = GeminiService(
            api_key=settings.gemini_api_key,
            text_model=settings.gemini_text_model,
            image_model=settings.gemini_image_model,
            backup_api_keys=settings.gemini_backup_api_keys,
            fallback_base_url=settings.llm_fallback_base_url,
            fallback_api_key=settings.llm_fallback_api_key,
            fallback_model=settings.llm_fallback_model,
        )
        self.owner_notifier = OwnerNotifier(self)
        self.email_sender = EmailSender(
            host=settings.smtp_host,
            port=settings.smtp_port,
            user=settings.smtp_user,
            password=settings.smtp_pass,
            from_addr=settings.smtp_from,
            webhook_url=settings.email_webhook_url,
            webhook_secret=settings.email_webhook_secret,
        )
        self.verify_portal = VerificationPortalServer(self)
        self._avatar_synced = False
        self._guild_cmds_cleared = False

    async def setup_hook(self) -> None:
        await self.db.connect()
        self.tree.on_error = self._on_app_command_error
        self.tree.interaction_check = self._check_verified_role_gate

        for ext in COGS:
            await self.load_extension(ext)
            logger.info("Loaded cog: %s", ext)

        if self.settings.verify_portal_enabled:
            try:
                await self.verify_portal.start()
            except Exception:
                logger.exception("Could not start private verification web portal")

        if self.settings.discord_guild_id:
            guild = discord.Object(id=self.settings.discord_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            logger.info("Synced %d slash commands to guild %s", len(synced), self.settings.discord_guild_id)
        else:
            synced = await self.tree.sync()
            logger.info("Synced %d slash commands globally", len(synced))

    async def _check_verified_role_gate(self, interaction: discord.Interaction) -> bool:
        """Require Verified AIUB Student role for student bot commands when enabled in a guild."""
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            return True
        if interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.manage_guild:
            return True
        cmd_name = interaction.command.name if interaction.command else ""
        if cmd_name in ("help", "verify-status", "setup-verification", "report-bug"):
            return True

        cfg = await self.db.get_guild_verification_config(interaction.guild.id)
        if not cfg or not cfg.get("require_verified_role") or not cfg.get("verified_role_id"):
            return True

        role_id = int(cfg["verified_role_id"])
        if any(r.id == role_id for r in interaction.user.roles):
            return True

        verify_url = f"{self.settings.verify_portal_base_url}/verify?guild_id={interaction.guild.id}"
        try:
            await interaction.response.send_message(
                "You need the **Verified AIUB Student** role to use student commands in this server.\n"
                f"Complete private AIUB ID verification here: {verify_url}\n"
                "*(Already verified? Run `/verify-status` to sync your role!)*",
                ephemeral=True,
            )
        except discord.HTTPException:
            pass
        return False

    async def _on_app_command_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        cmd_name = f"/{interaction.command.name}" if interaction.command else "unknown"
        logger.exception("Unhandled slash command error in %s", cmd_name)

        orig = getattr(error, "original", error)
        if isinstance(error, app_commands.MissingPermissions):
            message = "You do not have permission to use this command."
        elif isinstance(error, app_commands.CommandOnCooldown):
            message = f"Please wait {error.retry_after:.1f}s before using this command again."
        elif isinstance(orig, QuotaExhaustedError):
            message = (
                "AI replies are temporarily paused because all configured AI API credits/quotas are exhausted. "
                "Other tools like `/notices`, `/news`, `/memory-search`, `/routine`, `/seat`, and `/grades` still work normally!"
            )
            await self.owner_notifier.notify_problem(
                source="AI API Quota / Billing Depleted",
                summary=(
                    f"AI API quota/credits exhausted while running {cmd_name}. "
                    "Add a free unbilled AI Studio key (GEMINI_API_KEY/GEMINI_API_KEYS) or free Groq/OpenRouter key "
                    "(LLM_FALLBACK_BASE_URL / LLM_FALLBACK_API_KEY) in Render Environment."
                ),
                user=interaction.user,
                guild_name=interaction.guild.name if interaction.guild else None,
                exc=None,
            )
        else:
            message = "Oops, something broke while running that command—I've notified my creator so they can fix it!"
            await self.owner_notifier.notify_problem(
                source=f"Slash Command {cmd_name}",
                summary=f"Unhandled error while executing {cmd_name}.",
                user=interaction.user,
                guild_name=interaction.guild.name if interaction.guild else None,
                channel_name=getattr(interaction.channel, "name", None),
                exc=error,
            )

        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            pass

    async def close(self) -> None:
        await self.verify_portal.stop()
        await self.scraper.close()
        await self.db.close()
        await super().close()

    async def on_ready(self) -> None:
        logger.info("Logged in as %s (ID: %s)", self.user, self.user.id if self.user else "?")

        # Set a friendly live Discord presence
        try:
            await self.change_presence(
                activity=discord.Activity(
                    type=discord.ActivityType.listening,
                    name="AIUB Students • /ask & /voice-join",
                )
            )
        except discord.HTTPException:
            pass

        # Pre-resolve creator/owner ID for instant problem notifications
        await self.owner_notifier.resolve_owner()

        # Sync global creator-set nickname (seed DEFAULT_BOT_NICKNAME on fresh cloud containers)
        global_nick = await self.db.get_bot_nickname("global")
        if not global_nick and self.settings.default_bot_nickname:
            global_nick = self.settings.default_bot_nickname
            await self.db.set_bot_nickname("global", global_nick)
            logger.info("Seeded default global bot nickname: '%s'", global_nick)
        for guild in self.guilds:
            await self._sync_guild_nickname(guild, global_nick)

        # Clear any stale guild-scoped commands (e.g., removed /banner) when using global sync
        if not self.settings.discord_guild_id and not self._guild_cmds_cleared:
            self._guild_cmds_cleared = True
            for guild in self.guilds:
                try:
                    self.tree.clear_commands(guild=guild)
                    await self.tree.sync(guild=guild)
                    logger.info("Cleared stale guild-scoped commands in guild %s", guild.name)
                except discord.HTTPException:
                    logger.warning("Could not clear guild-scoped commands in guild %s", guild.name)

        # Set official AIUB logo as the bot's Discord avatar automatically if not already set
        if not self._avatar_synced and self.user is not None and self.user.avatar is None and AIUB_LOGO_PATH.exists():
            self._avatar_synced = True
            try:
                await self.user.edit(avatar=AIUB_LOGO_PATH.read_bytes())
                logger.info("Updated bot avatar to official AIUB logo (%s)", AIUB_LOGO_PATH)
            except discord.HTTPException:
                logger.warning("Could not update bot avatar (possibly rate-limited); continuing.")

        # Use Discord's own CDN URL for the bot's AIUB logo avatar in all embeds
        if self.user is not None:
            set_runtime_logo_url(str(self.user.display_avatar.url))

    async def _sync_guild_nickname(self, guild: discord.Guild, global_nick: str | None) -> None:
        me = guild.me
        if me is None:
            return
        target_nick = global_nick if global_nick else ("AIUB Student Bot" if me.display_name == "AIUB CSE Bot" else None)
        if target_nick and me.display_name != target_nick:
            try:
                await me.edit(nick=target_nick)
                logger.info("Synced server nickname to '%s' in guild %s", target_nick, guild.name)
            except discord.HTTPException:
                logger.info("Could not edit server nickname in guild %s (missing Change Nickname permission).", guild.name)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        global_nick = await self.db.get_bot_nickname("global")
        await self._sync_guild_nickname(guild, global_nick)


def run_bot() -> None:
    settings = load_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    if not settings.discord_token or settings.discord_token == "your_discord_bot_token_here":
        raise SystemExit("DISCORD_TOKEN is missing in .env. Copy .env.example to .env and configure it first.")

    try:
        bot = AIUBStudentBot(settings, enable_message_content=True, enable_members=True)
        bot.run(settings.discord_token, log_handler=None)
    except discord.errors.PrivilegedIntentsRequired:
        logger.warning(
            "One or more privileged intents (Server Members / Message Content) are not enabled in Discord Developer Portal. "
            "Trying fallback with Message Content only..."
        )
        try:
            bot = AIUBStudentBot(settings, enable_message_content=True, enable_members=False)
            bot.run(settings.discord_token, log_handler=None)
        except discord.errors.PrivilegedIntentsRequired:
            logger.warning("Falling back to default intents.")
            bot = AIUBStudentBot(settings, enable_message_content=False, enable_members=False)
            bot.run(settings.discord_token, log_handler=None)

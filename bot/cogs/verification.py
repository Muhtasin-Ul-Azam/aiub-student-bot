"""Discord-side AIUB verification security gate connected to the #rules section, plus 7-day expiry cleanup.

Security rule:
- The Discord bot ONLY sees Discord user IDs and approval/rejection status.
- ID card photos, student ID numbers, and OCR text NEVER appear in Discord messages or logs.
- Every non-rules channel and category is strictly locked behind the `Verified AIUB Student` role so
  both new and earlier unverified members see ONLY the server's Rules verification gate until verified.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.branding import AIUB_BLUE, apply_aiub_branding
from bot.services.verify_portal import delete_blob_files, post_verified_student_introduction

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)

VERIFIED_ROLE_NAME = "Verified AIUB Student"
RULES_CHANNEL_NAME = "rules"
LEGACY_VERIFY_CHANNEL_NAME = "verify"

_STAFF_CHANNEL_KEYWORDS = ("moderator", "mod-only", "admin-only", "staff-only", "mod-chat", "admin-chat")
_READONLY_CHANNEL_KEYWORDS = ("aiub-notices", "aiub-notice", "announcement", "announcements")


def _is_rules_channel_name(name: str) -> bool:
    low = (name or "").lower().strip()
    return low == RULES_CHANNEL_NAME or "rule" in low


def _is_staff_only_channel(name: str) -> bool:
    low = (name or "").lower().strip()
    return any(k in low for k in _STAFF_CHANNEL_KEYWORDS)


def _is_readonly_student_channel(ch: discord.abc.GuildChannel) -> bool:
    low = (ch.name or "").lower().strip()
    if isinstance(ch, discord.TextChannel) and ch.is_news():
        return True
    return any(k in low for k in _READONLY_CHANNEL_KEYWORDS)


class RulesVerificationView(discord.ui.View):
    """Persistent interactive security gate buttons attached to the #rules verification embed."""

    def __init__(self, bot: AIUBStudentBot, verify_url: str | None = None) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        if verify_url:
            self.add_item(
                discord.ui.Button(
                    label="Verify AIUB Student ID",
                    style=discord.ButtonStyle.link,
                    url=verify_url,
                )
            )

    @discord.ui.button(
        label="I Verified — Unlock Server",
        style=discord.ButtonStyle.success,
        custom_id="aiub_rules_verify_sync",
    )
    async def sync_verification(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "Please use this button inside the server's Rules channel.",
                ephemeral=True,
            )
            return

        verify_url = f"{self.bot.settings.verify_portal_base_url}/verify?guild_id={guild.id}"
        is_verified = await self.bot.db.is_user_verified_aiub(interaction.user.id)
        if not is_verified:
            await interaction.response.send_message(
                "Your AIUB student account is not verified yet.\n"
                f"Complete automatic `@student.aiub.edu` verification here: {verify_url}\n"
                "*(Check your Outlook Junk Email / Other folder if you do not see the 6-digit code.)*",
                ephemeral=True,
            )
            return

        cfg = await self.bot.db.get_guild_verification_config(guild.id)
        role = guild.get_role(int(cfg["verified_role_id"])) if cfg and cfg.get("verified_role_id") else None
        if role is None:
            role = discord.utils.find(lambda r: r.name.lower() == VERIFIED_ROLE_NAME.lower(), guild.roles)

        if role is None:
            await interaction.response.send_message(
                "Verification role is not configured yet. Please contact a server administrator.",
                ephemeral=True,
            )
            return

        if role in interaction.user.roles:
            await interaction.response.send_message(
                "You already have the **Verified AIUB Student** role — all server sections are unlocked.",
                ephemeral=True,
            )
            return

        try:
            await interaction.user.add_roles(role, reason="AIUB Rules Security Gate verification sync")
            await post_verified_student_introduction(guild, interaction.user.id, interaction.user.display_name)
            await interaction.response.send_message(
                "Verification confirmed! You now have the **Verified AIUB Student** role and full access to the server.",
                ephemeral=True,
            )
        except discord.HTTPException:
            await interaction.response.send_message(
                "Your verification is approved, but I could not assign the role right now. Please notify a server admin.",
                ephemeral=True,
            )


class VerificationCog(commands.Cog):
    """Manages Verified AIUB Student role gating connected to #rules, strict lockdown, and 7-day blob expiry."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot
        self._startup_verify_test_ran = False

    async def cog_load(self) -> None:
        # Register persistent button handler so 'I Verified — Unlock Server' works across bot restarts
        self.bot.add_view(RulesVerificationView(self.bot))
        self.expire_submissions_loop.start()

    async def cog_unload(self) -> None:
        self.expire_submissions_loop.cancel()

    @tasks.loop(hours=1)
    async def expire_submissions_loop(self) -> None:
        """Automatically expire unreviewed submissions after 7 days and delete encrypted photos."""
        try:
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            expired = await self.bot.db.expire_old_verifications(now_iso)
            for _, front_path, back_path in expired:
                delete_blob_files(front_path, back_path)
            if expired:
                logger.info("Expired %d unreviewed verification submission(s) and deleted encrypted blobs.", len(expired))
        except Exception:
            logger.exception("Error during 7-day verification expiry cleanup")

    @expire_submissions_loop.before_loop
    async def before_expire_submissions_loop(self) -> None:
        await self.bot.wait_until_ready()
        if not self._startup_verify_test_ran:
            self._startup_verify_test_ran = True
            for guild in list(self.bot.guilds):
                res = await self.configure_guild_verification(
                    guild,
                    require_verified_role=True,
                    lock_existing_channels=True,
                    post_banner_if_missing=True,
                )
                logger.info("Auto-enforced AIUB #rules verification gate in guild '%s' (%s): %s", guild.name, guild.id, res)

    async def _resolve_or_create_rules_gate_channel(
        self,
        guild: discord.Guild,
        verified_role: discord.Role,
        me: discord.Member,
    ) -> discord.TextChannel:
        """Connect verification gate to the server's Rules channel (or create #rules at position 0)."""
        rules_chan: discord.TextChannel | None = guild.rules_channel
        if rules_chan is None:
            rules_chan = discord.utils.find(lambda c: c.name.lower() == RULES_CHANNEL_NAME, guild.text_channels)
        if rules_chan is None:
            rules_chan = discord.utils.find(lambda c: _is_rules_channel_name(c.name), guild.text_channels)

        if rules_chan is None:
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(
                    view_channel=True,
                    read_message_history=True,
                    send_messages=False,
                    add_reactions=False,
                    create_public_threads=False,
                    create_private_threads=False,
                    send_messages_in_threads=False,
                ),
                verified_role: discord.PermissionOverwrite(
                    view_channel=True,
                    read_message_history=True,
                    send_messages=False,
                ),
                me: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    embed_links=True,
                    manage_messages=True,
                ),
            }
            rules_chan = await guild.create_text_channel(
                RULES_CHANNEL_NAME,
                overwrites=overwrites,
                position=0,
                topic="Server Rules & AIUB Student Verification Gate. Complete verification here to unlock all server sections.",
                reason="AIUB Student Bot rules security gate setup",
            )
        else:
            try:
                await rules_chan.set_permissions(
                    guild.default_role,
                    view_channel=True,
                    read_message_history=True,
                    send_messages=False,
                    add_reactions=False,
                    create_public_threads=False,
                    create_private_threads=False,
                    send_messages_in_threads=False,
                    reason="AIUB Student Bot rules security gate: allow unverified members to view Rules & verify",
                )
                await rules_chan.set_permissions(
                    verified_role,
                    view_channel=True,
                    read_message_history=True,
                    send_messages=False,
                    reason="AIUB Student Bot rules security gate: verified students can still read server rules",
                )
                await rules_chan.set_permissions(
                    me,
                    view_channel=True,
                    send_messages=True,
                    embed_links=True,
                    manage_messages=True,
                    reason="AIUB Student Bot rules security gate: bot management",
                )
            except discord.HTTPException:
                pass

        # Clean up any legacy standalone #verify channel created by older bot versions
        for legacy in list(guild.text_channels):
            if legacy.id == rules_chan.id:
                continue
            if legacy.name.lower() == LEGACY_VERIFY_CHANNEL_NAME:
                topic = (legacy.topic or "").lower()
                if "aiub" in topic or "verification gate" in topic or not topic:
                    try:
                        await legacy.delete(reason="Migrated verification gate into #rules security gate")
                        logger.info("Removed legacy #%s channel in guild '%s' (migrated to #%s)", legacy.name, guild.name, rules_chan.name)
                    except discord.HTTPException:
                        pass

        return rules_chan

    async def _lock_channel_for_verification(
        self,
        ch: discord.abc.GuildChannel,
        default_role: discord.Role,
        verified_role: discord.Role,
        me: discord.Member | None = None,
    ) -> bool:
        """Strictly deny @everyone and non-admin overwrites; unlock for Verified AIUB Student (except staff-only channels)."""
        try:
            # Strip explicit view_channel=True overwrites on non-admin, non-bot roles AND members
            for target, ow in list(ch.overwrites.items()):
                if target.id in (default_role.id, verified_role.id):
                    continue
                if me is not None and target.id == me.id:
                    continue
                if isinstance(target, discord.Role):
                    if target.managed or target.permissions.administrator:
                        continue
                    if ow.view_channel is True:
                        await ch.set_permissions(
                            target,
                            view_channel=False,
                            send_messages=False if not isinstance(ch, (discord.VoiceChannel, discord.StageChannel)) else None,
                            reason="AIUB verification lockdown: unverified members must verify in #rules first",
                        )
                elif isinstance(target, discord.Member):
                    if target.bot or target.guild_permissions.administrator:
                        continue
                    if ow.view_channel is True:
                        await ch.set_permissions(
                            target,
                            view_channel=False,
                            reason="AIUB verification lockdown: unverified members must verify in #rules first",
                        )

            staff_only = _is_staff_only_channel(ch.name)
            readonly_student = _is_readonly_student_channel(ch)

            if isinstance(ch, discord.CategoryChannel):
                await ch.set_permissions(
                    default_role,
                    view_channel=False,
                    send_messages=False,
                    connect=False,
                    read_message_history=False,
                    reason="AIUB verification lockdown: unverified members cannot access server sections",
                )
                if not staff_only:
                    await ch.set_permissions(
                        verified_role,
                        view_channel=True,
                        send_messages=True,
                        connect=True,
                        read_message_history=True,
                        reason="AIUB verification lockdown: unlock for Verified AIUB Student",
                    )
                return True

            if isinstance(ch, (discord.TextChannel, discord.ForumChannel)):
                await ch.set_permissions(
                    default_role,
                    view_channel=False,
                    send_messages=False,
                    read_message_history=False,
                    reason="AIUB verification lockdown: unverified members must verify in #rules first",
                )
                if not staff_only:
                    await ch.set_permissions(
                        verified_role,
                        view_channel=True,
                        send_messages=False if readonly_student else True,
                        read_message_history=True,
                        reason="AIUB verification lockdown: unlock for Verified AIUB Student",
                    )
                else:
                    # Ensure regular verified students cannot view moderator/admin-only channels
                    if ch.overwrites_for(verified_role).view_channel is True:
                        await ch.set_permissions(verified_role, overwrite=None, reason="Preserve staff-only channel")
                return True

            if isinstance(ch, (discord.VoiceChannel, discord.StageChannel)):
                await ch.set_permissions(
                    default_role,
                    view_channel=False,
                    connect=False,
                    speak=False,
                    reason="AIUB verification lockdown: unverified members must verify in #rules first",
                )
                if not staff_only:
                    await ch.set_permissions(
                        verified_role,
                        view_channel=True,
                        connect=True,
                        speak=True,
                        reason="AIUB verification lockdown: unlock for Verified AIUB Student",
                    )
                return True
        except discord.HTTPException:
            return False
        return False

    async def configure_guild_verification(
        self,
        guild: discord.Guild,
        *,
        require_verified_role: bool = True,
        lock_existing_channels: bool = True,
        post_banner_if_missing: bool = False,
    ) -> dict[str, object]:
        """Connect Verified AIUB Student security gate to #rules and enforce strict server-wide channel lockdown."""
        me = guild.me
        if me is None or not (me.guild_permissions.manage_roles and me.guild_permissions.manage_channels):
            return {"ok": False, "reason": "Missing Manage Roles or Manage Channels permission"}

        role = discord.utils.find(lambda r: r.name.lower() == VERIFIED_ROLE_NAME.lower(), guild.roles)
        if role is None:
            role = await guild.create_role(
                name=VERIFIED_ROLE_NAME,
                color=AIUB_BLUE,
                reason="AIUB Student Bot verification gate setup",
            )

        rules_chan = await self._resolve_or_create_rules_gate_channel(guild, role, me)

        await self.bot.db.set_guild_verification_config(
            guild.id,
            verified_role_id=role.id,
            verify_channel_id=rules_chan.id,
            require_verified_role=require_verified_role,
        )

        # Strip guild-wide view_channel from @everyone so unverified members ONLY see #rules
        try:
            default_perms = guild.default_role.permissions
            if default_perms.view_channel or default_perms.send_messages or default_perms.connect:
                new_perms = discord.Permissions(default_perms.value)
                new_perms.update(view_channel=False, send_messages=False, connect=False)
                await guild.default_role.edit(
                    permissions=new_perms,
                    reason="AIUB verification lockdown: unverified members must verify in #rules first",
                )
        except discord.HTTPException:
            logger.debug("Could not edit @everyone base permissions in guild %s (continuing with channel locks)", guild.name)

        locked_count = 0
        if lock_existing_channels:
            for ch in list(guild.channels):
                if ch.id == rules_chan.id:
                    continue
                if await self._lock_channel_for_verification(ch, guild.default_role, role, me):
                    locked_count += 1

        verify_url = f"{self.bot.settings.verify_portal_base_url}/verify?guild_id={guild.id}"
        should_post = True
        if post_banner_if_missing:
            try:
                async for msg in rules_chan.history(limit=10):
                    if (
                        self.bot.user
                        and msg.author.id == self.bot.user.id
                        and msg.embeds
                        and any("Verification Gate" in (e.title or "") for e in msg.embeds)
                    ):
                        should_post = False
                        break
            except discord.HTTPException:
                pass

        if should_post:
            embed = discord.Embed(
                title="Server Rules & AIUB Student Verification Gate",
                description=(
                    "Welcome to the server. All channels and sections are protected by the **AIUB Student Verification Gate**.\n\n"
                    "**Server Guidelines**\n"
                    "1. Respect all students, faculty members, and staff at all times.\n"
                    "2. Never share AIUB ID card photos, passwords, or private student data in public channels or DMs.\n"
                    "3. Use the appropriate academic and department course channels once verified.\n\n"
                    "**How to Unlock All Server Sections (~30 seconds)**\n"
                    f"1. Click **Verify AIUB Student ID** below (or open **[AIUB Verification Portal]({verify_url})**).\n"
                    "2. Sign in with Discord, scan your AIUB Student ID card locally (front & back), and enter your `XX-XXXXX-X` ID.\n"
                    "3. Enter the 6-digit verification code sent to your official `@student.aiub.edu` Outlook email.\n"
                    "4. Your **`Verified AIUB Student`** role unlocks every section automatically. Already verified? Click **I Verified — Unlock Server** below.\n\n"
                    "*Note: If you do not see the 6-digit verification email, check your Outlook **Junk Email** folder or **Other** tab.*"
                ),
                color=AIUB_BLUE,
            )
            apply_aiub_branding(
                embed,
                footer_text="AIUB Student Bot • Rules Security Gate • Verification Required",
                show_thumbnail=True,
            )
            view = RulesVerificationView(self.bot, verify_url=verify_url)
            try:
                gate_msg = await rules_chan.send(embed=embed, view=view)
                try:
                    await gate_msg.pin(reason="Pin AIUB Student Verification Gate in #rules")
                except discord.HTTPException:
                    pass
            except discord.HTTPException:
                logger.warning("Could not post verification gate embed in #%s (%s)", rules_chan.name, guild.name)

        return {
            "ok": True,
            "role": role,
            "verify_chan": rules_chan,
            "locked_count": locked_count,
            "verify_url": verify_url,
        }

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild) -> None:
        """Automatically connect #rules verification gate and lock all sections when joining ANY server."""
        res = await self.configure_guild_verification(
            guild,
            require_verified_role=True,
            lock_existing_channels=True,
            post_banner_if_missing=True,
        )
        logger.info("Auto-locked newly joined guild '%s' (%s) via #rules gate: %s", guild.name, guild.id, res)

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        """Automatically lock any newly created non-rules channel/category behind Verified AIUB Student."""
        guild = channel.guild
        cfg = await self.bot.db.get_guild_verification_config(guild.id)
        if not cfg or not cfg.get("verified_role_id"):
            return
        if cfg.get("verify_channel_id") and channel.id == int(cfg["verify_channel_id"]):
            return
        if guild.rules_channel and channel.id == guild.rules_channel.id:
            return
        # Skip if already created with @everyone view_channel=False (e.g., by CoursesCog or NoticesCog)
        if channel.overwrites_for(guild.default_role).view_channel is False:
            return
        role = guild.get_role(int(cfg["verified_role_id"]))
        if role is not None:
            await self._lock_channel_for_verification(channel, guild.default_role, role, guild.me)

    @commands.Cog.listener()
    async def on_guild_channel_update(
        self,
        before: discord.abc.GuildChannel,
        after: discord.abc.GuildChannel,
    ) -> None:
        """Self-heal lockdown if a non-rules channel's @everyone view_channel permission is accidentally opened."""
        del before
        guild = after.guild
        cfg = await self.bot.db.get_guild_verification_config(guild.id)
        if not cfg or not cfg.get("require_verified_role") or not cfg.get("verified_role_id"):
            return
        if cfg.get("verify_channel_id") and after.id == int(cfg["verify_channel_id"]):
            return
        if guild.rules_channel and after.id == guild.rules_channel.id:
            return
        # Only intervene if @everyone view_channel is not explicitly False
        if after.overwrites_for(guild.default_role).view_channel is False:
            return
        role = guild.get_role(int(cfg["verified_role_id"]))
        if role is not None:
            await self._lock_channel_for_verification(after, guild.default_role, role, guild.me)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        cfg = await self.bot.db.get_guild_verification_config(member.guild.id)
        if not cfg:
            await self.configure_guild_verification(
                member.guild,
                require_verified_role=True,
                lock_existing_channels=True,
                post_banner_if_missing=True,
            )
            cfg = await self.bot.db.get_guild_verification_config(member.guild.id)
            if not cfg:
                return

        role_id = cfg.get("verified_role_id")
        role = member.guild.get_role(int(role_id)) if role_id else None

        # If already verified on the private verification page, assign Verified AIUB Student and introduce them!
        if await self.bot.db.is_user_verified_aiub(member.id):
            if role is not None:
                try:
                    await member.add_roles(role, reason="AIUB ID verification already approved")
                except discord.HTTPException:
                    pass
            await post_verified_student_introduction(member.guild, member.id, member.display_name)
            return

        verify_url = f"{self.bot.settings.verify_portal_base_url}/verify?guild_id={member.guild.id}"
        # Notify the new member in #rules AND via DM so they immediately know how to unlock the server
        ch_id = cfg.get("verify_channel_id")
        ch = member.guild.get_channel(int(ch_id)) if ch_id else None
        if isinstance(ch, discord.TextChannel):
            try:
                await ch.send(
                    f"Welcome {member.mention}! All server sections are locked until you verify as an AIUB student.\n"
                    f"**Verify automatically in ~30s:** {verify_url}\n"
                    "*(Check your Outlook Junk Email / Other folder if you do not see the 6-digit code.)*",
                    delete_after=180,
                )
            except discord.HTTPException:
                pass
        try:
            await member.send(
                f"Welcome to **{member.guild.name}**! To unlock all channels in this server, verify your AIUB student status here:\n"
                f"{verify_url}\n"
                "*(Automatic 24/7 verification via your `@student.aiub.edu` email — check Outlook Junk/Other if needed.)*"
            )
        except discord.HTTPException:
            pass

    @app_commands.command(
        name="setup-verification",
        description="[Admin] Connect the AIUB Student verification gate to #rules and lock all server sections.",
    )
    @app_commands.describe(
        require_verified_role="Require Verified AIUB Student role for bot commands & channels (default: True).",
        lock_existing_channels="Hide all other channels from unverified members so they only see #rules.",
    )
    @app_commands.default_permissions(manage_guild=True)
    async def setup_verification(
        self,
        interaction: discord.Interaction,
        require_verified_role: bool = True,
        lock_existing_channels: bool = True,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        res = await self.configure_guild_verification(
            interaction.guild,
            require_verified_role=require_verified_role,
            lock_existing_channels=lock_existing_channels,
        )
        if not res.get("ok"):
            await interaction.followup.send(
                f"Could not set up verification: {res.get('reason')}. "
                "Please ensure I have **Manage Roles** and **Manage Channels** permissions.",
                ephemeral=True,
            )
            return

        role = res["role"]
        rules_chan = res["verify_chan"]
        locked_count = res["locked_count"]
        verify_url = res["verify_url"]
        await interaction.followup.send(
            f"Rules Security Gate configured!\n"
            f"• Verified Role: {role.mention}\n"
            f"• Rules Security Gate: {rules_chan.mention}\n"
            f"• Locked **{locked_count}** channel(s)/category(ies) so unverified members ONLY see {rules_chan.mention}\n"
            f"• Bot commands gated behind `Verified AIUB Student`: `{require_verified_role}`\n"
            f"• Verification Portal: {verify_url}\n"
            f"• Creator Review Page: {self.bot.settings.verify_portal_base_url}/review",
            ephemeral=True,
        )

    @app_commands.command(
        name="verify-status",
        description="Privately check your AIUB Student verification status.",
    )
    async def verify_status(self, interaction: discord.Interaction) -> None:
        sub = await self.bot.db.get_verification_submission(interaction.user.id)
        gid_suffix = f"?guild_id={interaction.guild_id}" if interaction.guild_id else ""
        verify_url = f"{self.bot.settings.verify_portal_base_url}/verify{gid_suffix}"
        if sub is None:
            await interaction.response.send_message(
                f"You have not submitted an AIUB ID verification yet.\nStart privately here: {verify_url}",
                ephemeral=True,
            )
            return

        status = sub["status"]
        # If approved and in a guild with a verified role, make sure they have the role
        if status == "approved" and interaction.guild and isinstance(interaction.user, discord.Member):
            cfg = await self.bot.db.get_guild_verification_config(interaction.guild.id)
            if cfg and cfg.get("verified_role_id"):
                role = interaction.guild.get_role(int(cfg["verified_role_id"]))
                if role and role not in interaction.user.roles:
                    try:
                        await interaction.user.add_roles(role, reason="AIUB verification approved")
                    except discord.HTTPException:
                        pass

        note = f"\nNote: {sub['note']}" if sub.get("note") else ""
        await interaction.response.send_message(
            f"Your AIUB verification status: **`{status.upper()}`**{note}\nPrivate verification page: {verify_url}",
            ephemeral=True,
        )


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(VerificationCog(bot))

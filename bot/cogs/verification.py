"""Discord-side AIUB verification gate, #verify setup, and 7-day expiry cleanup.

Security rule:
- The Discord bot ONLY sees Discord user IDs and approval/rejection status.
- ID card photos, student ID numbers, and OCR text NEVER appear in Discord messages or logs.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.branding import AIUB_BLUE, apply_aiub_branding
from bot.services.verify_portal import delete_blob_files

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)

VERIFIED_ROLE_NAME = "Verified AIUB Student"
VERIFY_CHANNEL_NAME = "verify"


class VerificationCog(commands.Cog):
    """Manages Verified AIUB Student role gating, #verify channel, and 7-day blob expiry."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot
        self._startup_verify_test_ran = False

    async def cog_load(self) -> None:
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
        if os.getenv("TEST_VERIFY_SETUP_ON_START") == "1" and not self._startup_verify_test_ran:
            self._startup_verify_test_ran = True
            for guild in list(self.bot.guilds):
                res = await self.configure_guild_verification(guild, require_verified_role=True, lock_existing_channels=True)
                logger.info("Verification test-run in guild '%s' (%s): %s", guild.name, guild.id, res)

    async def configure_guild_verification(
        self,
        guild: discord.Guild,
        *,
        require_verified_role: bool = True,
        lock_existing_channels: bool = True,
    ) -> dict[str, object]:
        """Set up Verified AIUB Student role, #verify channel, and existing-member channel gate for a guild."""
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

        verify_chan = discord.utils.find(lambda c: c.name.lower() == VERIFY_CHANNEL_NAME, guild.text_channels)
        if verify_chan is None:
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True),
                role: discord.PermissionOverwrite(view_channel=False),
                me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True),
            }
            verify_chan = await guild.create_text_channel(
                VERIFY_CHANNEL_NAME,
                overwrites=overwrites,
                topic="Private AIUB ID verification gate. Never post ID photos in Discord!",
                reason="AIUB Student Bot verification gate setup",
            )

        await self.bot.db.set_guild_verification_config(
            guild.id,
            verified_role_id=role.id,
            verify_channel_id=verify_chan.id,
            require_verified_role=require_verified_role,
        )

        locked_count = 0
        if lock_existing_channels:
            for ch in list(guild.channels):
                if ch.id == verify_chan.id:
                    continue
                if isinstance(ch, (discord.TextChannel, discord.VoiceChannel, discord.ForumChannel, discord.StageChannel)):
                    try:
                        await ch.set_permissions(
                            guild.default_role,
                            view_channel=False,
                            reason="AIUB verification gate: existing unverified members must verify first",
                        )
                        await ch.set_permissions(
                            role,
                            view_channel=True,
                            reason="AIUB verification gate: unlock for Verified AIUB Student",
                        )
                        locked_count += 1
                    except discord.HTTPException:
                        pass

        verify_url = f"{self.bot.settings.verify_portal_base_url}/verify?guild_id={guild.id}"
        embed = discord.Embed(
            title="AIUB Student Automatic 24/7 Verification",
            description=(
                "Both **new and existing members** without the `Verified AIUB Student` role can verify **automatically in ~30 seconds** using their official `@student.aiub.edu` email:\n\n"
                f"🔗 **[Open Private AIUB Verification Page]({verify_url})**\n\n"
                "1. Sign in with Discord.\n"
                "2. Scan your AIUB ID card locally (optional, auto-fills your ID) or enter your `XX-XXXXX-X` ID.\n"
                "3. Enter the 6-digit code sent to your `@student.aiub.edu` Outlook inbox to unlock **`Verified AIUB Student`** instantly!\n"
                "• **Can't find the verification code email?** Check your Outlook **Junk Email** folder or **Other** tab (and mark it *Not junk*).\n"
                "• **Never** post ID card photos in Discord or DMs. Check your status anytime with `/verify-status`."
            ),
            color=AIUB_BLUE,
        )
        apply_aiub_branding(embed, footer_text="Automatic 24/7 Verification • No ID photos stored", show_thumbnail=True)
        await verify_chan.send(embed=embed)

        return {
            "ok": True,
            "role": role,
            "verify_chan": verify_chan,
            "locked_count": locked_count,
            "verify_url": verify_url,
        }

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        cfg = await self.bot.db.get_guild_verification_config(member.guild.id)
        if not cfg:
            return

        role_id = cfg.get("verified_role_id")
        role = member.guild.get_role(int(role_id)) if role_id else None

        # If already approved on the private verification page, assign the Verified AIUB Student role
        if await self.bot.db.is_user_verified_aiub(member.id):
            if role is not None:
                try:
                    await member.add_roles(role, reason="AIUB ID verification already approved")
                except discord.HTTPException:
                    pass
            return

        # Otherwise direct unverified members to #verify (never ask for ID photos in Discord!)
        ch_id = cfg.get("verify_channel_id")
        ch = member.guild.get_channel(int(ch_id)) if ch_id else None
        if isinstance(ch, discord.TextChannel):
            verify_url = f"{self.bot.settings.verify_portal_base_url}/verify?guild_id={member.guild.id}"
            try:
                await ch.send(
                    f"Welcome {member.mention}! To unlock student channels, please complete private AIUB ID verification here:\n"
                    f"🔗 {verify_url}\n"
                    "*(Never post ID card photos in Discord — all uploads are end-to-end encrypted in your browser on the private page.)*",
                    delete_after=120,
                )
            except discord.HTTPException:
                pass

    @app_commands.command(
        name="setup-verification",
        description="[Admin] Set up Verified AIUB Student role, #verify gate, and lock channels.",
    )
    @app_commands.describe(
        require_verified_role="Require Verified AIUB Student role for bot commands & channels (default: True).",
        lock_existing_channels="Hide existing channels from unverified members so they only see #verify.",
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
        verify_chan = res["verify_chan"]
        locked_count = res["locked_count"]
        verify_url = res["verify_url"]
        await interaction.followup.send(
            f"Verification gate configured!\n"
            f"• Role: {role.mention}\n"
            f"• Channel: {verify_chan.mention}\n"
            f"• Locked **{locked_count}** existing channel(s) so earlier unverified members only see {verify_chan.mention}\n"
            f"• Bot commands gated behind `Verified AIUB Student`: `{require_verified_role}`\n"
            f"• Private Page: {verify_url}\n"
            f"• Creator Review Page: {self.bot.settings.verify_portal_base_url}/review\n\n"
            "**Tip:** Disable ordinary server invites so new students enter exclusively through verification!",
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
                f"You haven't submitted an AIUB ID verification yet.\nStart privately here: {verify_url}",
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

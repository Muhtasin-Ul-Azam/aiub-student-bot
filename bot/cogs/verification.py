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
from bot.services.verify_portal import delete_blob_files, post_verified_student_introduction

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
        if not self._startup_verify_test_ran:
            self._startup_verify_test_ran = True
            for guild in list(self.bot.guilds):
                res = await self.configure_guild_verification(
                    guild,
                    require_verified_role=True,
                    lock_existing_channels=True,
                    post_banner_if_missing=True,
                )
                logger.info("Auto-enforced AIUB verification lock in guild '%s' (%s): %s", guild.name, guild.id, res)

    async def _lock_channel_for_verification(
        self,
        ch: discord.abc.GuildChannel,
        default_role: discord.Role,
        verified_role: discord.Role,
    ) -> bool:
        """Deny @everyone from viewing/entering a channel or category; unlock strictly for Verified AIUB Student."""
        try:
            if isinstance(ch, discord.CategoryChannel):
                await ch.set_permissions(
                    default_role,
                    view_channel=False,
                    send_messages=False,
                    connect=False,
                    reason="AIUB verification lockdown: unverified members cannot access server sections",
                )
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
                    reason="AIUB verification lockdown: unverified members must verify first",
                )
                await ch.set_permissions(
                    verified_role,
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    reason="AIUB verification lockdown: unlock for Verified AIUB Student",
                )
                return True
            if isinstance(ch, (discord.VoiceChannel, discord.StageChannel)):
                await ch.set_permissions(
                    default_role,
                    view_channel=False,
                    connect=False,
                    speak=False,
                    reason="AIUB verification lockdown: unverified members must verify first",
                )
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
        """Set up Verified AIUB Student role, #verify channel, and strict server-wide channel lockdown."""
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
        else:
            # Ensure #verify permissions stay strictly enforced on every sync
            try:
                await verify_chan.set_permissions(
                    guild.default_role,
                    view_channel=True,
                    send_messages=False,
                    read_message_history=True,
                )
                await verify_chan.set_permissions(role, view_channel=False)
                await verify_chan.set_permissions(me, view_channel=True, send_messages=True, embed_links=True)
            except discord.HTTPException:
                pass

        await self.bot.db.set_guild_verification_config(
            guild.id,
            verified_role_id=role.id,
            verify_channel_id=verify_chan.id,
            require_verified_role=require_verified_role,
        )

        # Strip guild-wide view_channel from @everyone so no unverified member (new or earlier) can see any channel except #verify
        try:
            default_perms = guild.default_role.permissions
            if default_perms.view_channel:
                new_perms = discord.Permissions(default_perms.value)
                new_perms.update(view_channel=False, send_messages=False, connect=False)
                await guild.default_role.edit(
                    permissions=new_perms,
                    reason="AIUB verification lockdown: unverified members must verify in #verify first",
                )
        except discord.HTTPException:
            logger.debug("Could not edit @everyone base permissions in guild %s (continuing with channel locks)", guild.name)

        locked_count = 0
        if lock_existing_channels:
            for ch in list(guild.channels):
                if ch.id == verify_chan.id:
                    continue
                # Also revoke explicit view_channel=True overwrites on non-admin, non-bot roles so earlier members must verify
                for target, ow in list(ch.overwrites.items()):
                    if (
                        isinstance(target, discord.Role)
                        and target.id not in (guild.default_role.id, role.id)
                        and not target.managed
                        and not target.permissions.administrator
                        and ow.view_channel is True
                    ):
                        try:
                            await ch.set_permissions(
                                target,
                                view_channel=False,
                                reason="AIUB verification lockdown: earlier members must verify first",
                            )
                        except discord.HTTPException:
                            pass
                if await self._lock_channel_for_verification(ch, guild.default_role, role):
                    locked_count += 1

        verify_url = f"{self.bot.settings.verify_portal_base_url}/verify?guild_id={guild.id}"
        should_post = True
        if post_banner_if_missing:
            try:
                async for msg in verify_chan.history(limit=6):
                    if self.bot.user and msg.author.id == self.bot.user.id and msg.embeds:
                        should_post = False
                        break
            except discord.HTTPException:
                pass

        if should_post:
            embed = discord.Embed(
                title="AIUB Student Automatic 24/7 Verification",
                description=(
                    "Both **new and existing members** without the `Verified AIUB Student` role must verify **automatically in ~30 seconds** using their official `@student.aiub.edu` email to unlock server channels:\n\n"
                    f"🔗 **[Open Private AIUB Verification Page]({verify_url})**\n\n"
                    "1. Sign in with Discord.\n"
                    "2. Scan your AIUB ID card locally (front & back) and enter your `XX-XXXXX-X` ID.\n"
                    "3. Enter the 6-digit code sent to your `@student.aiub.edu` Outlook inbox to unlock **`Verified AIUB Student`** instantly!\n"
                    "• **Can't find the verification code email?** Check your Outlook **Junk Email** folder or **Other** tab (and mark it *Not junk*).\n"
                    "• **Never** post ID card photos in Discord or DMs. Check your status anytime with `/verify-status`."
                ),
                color=AIUB_BLUE,
            )
            apply_aiub_branding(embed, footer_text="Automatic 24/7 Verification • All channels locked until verified", show_thumbnail=True)
            await verify_chan.send(embed=embed)

        return {
            "ok": True,
            "role": role,
            "verify_chan": verify_chan,
            "locked_count": locked_count,
            "verify_url": verify_url,
        }

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild) -> None:
        """Automatically take over verification lockdown the moment the bot joins ANY server."""
        res = await self.configure_guild_verification(
            guild,
            require_verified_role=True,
            lock_existing_channels=True,
            post_banner_if_missing=True,
        )
        logger.info("Auto-locked newly joined guild '%s' (%s): %s", guild.name, guild.id, res)

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        """Automatically lock any newly created channel/category behind Verified AIUB Student."""
        guild = channel.guild
        cfg = await self.bot.db.get_guild_verification_config(guild.id)
        if not cfg or not cfg.get("verified_role_id"):
            return
        if cfg.get("verify_channel_id") and channel.id == int(cfg["verify_channel_id"]):
            return
        if channel.name.lower() == VERIFY_CHANNEL_NAME:
            return
        # Skip if already created with @everyone view_channel=False (e.g., by CoursesCog) to avoid redundant API calls
        if channel.overwrites_for(guild.default_role).view_channel is False:
            return
        role = guild.get_role(int(cfg["verified_role_id"]))
        if role is not None:
            await self._lock_channel_for_verification(channel, guild.default_role, role)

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
        # Notify the new member in #verify AND via DM so they immediately know how to unlock the server
        ch_id = cfg.get("verify_channel_id")
        ch = member.guild.get_channel(int(ch_id)) if ch_id else None
        if isinstance(ch, discord.TextChannel):
            try:
                await ch.send(
                    f"Welcome {member.mention}! All server sections are locked until you verify as an AIUB student.\n"
                    f"🔗 **Verify automatically in ~30s:** {verify_url}\n"
                    "*(Check your Outlook Junk/Other folder if you don't see the 6-digit code email!)*",
                    delete_after=180,
                )
            except discord.HTTPException:
                pass
        try:
            await member.send(
                f"Welcome to **{member.guild.name}**! To unlock all channels in this server, verify your AIUB student status here:\n"
                f"🔗 {verify_url}\n"
                "*(Automatic 24/7 verification via your `@student.aiub.edu` email — check Outlook Junk/Other if needed.)*"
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

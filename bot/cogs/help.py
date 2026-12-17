"""Clear point-of-entry /help command for AIUB Student Bot (Top.gg guideline compliant)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.branding import AIUB_BLUE, apply_aiub_branding

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot


class HelpCog(commands.Cog):
    """Provides a clear, structured /help command listing all bot features."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="help",
        description="View all commands and features of AIUB Student Bot.",
    )
    async def help_command(self, interaction: discord.Interaction) -> None:
        nick = await self.bot.db.get_bot_nickname("global")
        wake_note = f" (or call me **{nick}**!)" if nick else ""

        embed = discord.Embed(
            title="AIUB Student Bot — Help & Commands",
            description=(
                f"Your friendly AIUB companion for live official notices, AIUB knowledge, tutoring, "
                f"faculty emails, voice chat, and private academic tools! "
                f"Chat with me anytime via DM, `@mention`{wake_note}, or slash commands."
            ),
            color=AIUB_BLUE,
        )

        embed.add_field(
            name="AI Chat & Study Tutoring",
            value=(
                "• `/ask` — Ask any AIUB, academic, or general question\n"
                "• `/tutor` — Step-by-step tutoring across all AIUB faculties\n"
                "• `/email` — Draft a professional email to an AIUB faculty member\n"
                "• `/chat-reset` — Clear your short-term conversation memory"
            ),
            inline=False,
        )
        embed.add_field(
            name="AIUB Official Notices, News & Applications",
            value=(
                "• `/notices` — Latest official notices from `aiub.edu` with PDF links\n"
                "• `/news` — Latest official AIUB News & Events (seminars, fairs, clubs & campus highlights)\n"
                "• `/applications` — Official AIUB portal forms, links & workflows\n"
                "• `/dm-notices` — Turn automatic AIUB notice & news alerts in your DM ON or OFF\n"
                "• `/remember` & `/memory-search` — Submit & search fact-checked temporary or permanent AIUB memory"
            ),
            inline=False,
        )
        embed.add_field(
            name="Voice Chat",
            value=(
                "• `/voice-join` / `/voice-leave` — Join or leave your voice channel (just call **Zoro** live!)\n"
                "• `/voice-chat` — Type a message and hear Zoro reply aloud in VC"
            ),
            inline=False,
        )
        embed.add_field(
            name="Private Student Records & Exam Seats (Encrypted, Opt-In)",
            value=(
                "• `/verify-status` — Sync your Verified AIUB Student role\n"
                "• `/verify-id` — Privately link your AIUB Student ID (`XX-XXXXX-X`)\n"
                "• `/seat` — Privately check your own official exam seat assignments\n"
                "• `/import-grades` & `/grades` — Privately import & view your grades\n"
                "• `/routine` — Interactive Weekly Routine Builder (add courses → click **OK** → get **PNG image**!)\n"
                "• `/routine-add` & `/routine-remove` — Quick slash shortcuts to add/remove a class slot\n"
                "• `/import-schedule` & `/schedule` — Import or view your weekly timetable (+ PNG download)\n"
                "• `/delete-my-data` — Permanently delete all of your saved records"
            ),
            inline=False,
        )
        embed.add_field(
            name="User Manual & Support",
            value=(
                f"• **Official User Manual (PDF):** {self.bot.settings.verify_portal_base_url}/manual\n"
                "• `/report-bug` — Notify the bot creator about any issue"
            ),
            inline=False,
        )

        owner = await self.bot.owner_notifier.resolve_owner()
        is_creator = owner is not None and interaction.user.id == owner.id
        is_admin = isinstance(interaction.user, discord.Member) and (
            interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.manage_guild
        )
        if is_creator or is_admin:
            admin_lines = [
                "• `/setup-aiub-section` — Create dedicated `#aiub-notices` & `#aiub-student-chat`",
                "• `/notices-subscribe` & `/chat-channel` — Configure existing channels",
                "• `/setup-verification` — Connect the `#rules` Security Gate and lock all server sections",
                "• `/setup-courses` & `/course-add` — Enable/disable AIUB department & Guided Learning course sections",
                "• `/memory-review`, `/memory-approve`, `/memory-reject`, `/memory-delete` — Review & manage AIUB memory submissions",
                "• `/seat-upload`, `/seat-plans`, `/seat-approve`, `/seat-delete` — Manage exam seat plans",
            ]
            if is_creator:
                admin_lines.insert(0, "• `/nickname` — Set Zoro's global wake-word nickname *(Creator Only)*")
                admin_lines.insert(1, "• `/aiub-sync` — Force refresh of `aiub.edu` Knowledge Base *(Creator Only)*")
            embed.add_field(
                name="Creator & Server Admin Tools",
                value="\n".join(admin_lines),
                inline=False,
            )

        apply_aiub_branding(
            embed,
            footer_text="Never asks for AIUB Portal passwords • Personal records are never sent to AI",
            show_thumbnail=True,
        )
        await interaction.response.send_message(embed=embed, ephemeral=(is_creator or is_admin))


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(HelpCog(bot))

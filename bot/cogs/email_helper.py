"""Faculty email drafting assistant for AIUB students."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.branding import AIUB_BLUE, apply_aiub_branding
from bot.services.gemini_service import PrivacyViolationError

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)


def _split_field_chunks(text: str, max_len: int = 1000) -> list[str]:
    if len(text) <= max_len:
        return [text]
    parts: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= max_len:
            parts.append(remaining)
            break
        idx = remaining.rfind("\n", 0, max_len)
        if idx <= 0:
            idx = remaining.rfind(" ", 0, max_len)
        if idx <= 0:
            idx = max_len
        parts.append(remaining[:idx].rstrip())
        remaining = remaining[idx:].lstrip()
    return parts[:5]


class EmailHelperCog(commands.Cog):
    """Helps students draft professional emails to AIUB faculty."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="email",
        description="Draft a professional email to an AIUB faculty member (private reply).",
    )
    @app_commands.describe(
        faculty_name="Faculty member's name or title (e.g., Dr. Rahman / Professor).",
        course="Course name or code (e.g., CSC 2211 Algorithms, Section A).",
        purpose="Reason for emailing the faculty member.",
        details="Key details to include (do not paste your AIUB Student ID or grades).",
        tone="Preferred tone of the email.",
    )
    @app_commands.choices(
        purpose=[
            app_commands.Choice(name="Makeup / Missed Exam Request", value="Makeup / Missed Exam Request"),
            app_commands.Choice(name="Consultation / Office Hours Appointment", value="Consultation / Office Hours Appointment"),
            app_commands.Choice(name="Class Absence / Medical Notice", value="Class Absence / Medical Notice"),
            app_commands.Choice(name="Grade / Script Review Inquiry", value="Grade / Script Review Inquiry"),
            app_commands.Choice(name="Project / Thesis / Internship Supervision", value="Project / Thesis / Internship Supervision"),
            app_commands.Choice(name="Assignment / Deadline Clarification", value="Assignment / Deadline Clarification"),
            app_commands.Choice(name="Other Academic Request", value="General Academic Inquiry"),
        ],
        tone=[
            app_commands.Choice(name="Formal (Recommended)", value="Formal"),
            app_commands.Choice(name="Polite & Concise", value="Polite and Concise"),
            app_commands.Choice(name="Polite Follow-up", value="Polite Follow-up"),
        ],
    )
    async def email(
        self,
        interaction: discord.Interaction,
        faculty_name: str,
        course: str,
        purpose: app_commands.Choice[str],
        details: str,
        tone: app_commands.Choice[str] | None = None,
    ) -> None:
        if not details.strip():
            await interaction.response.send_message("Please provide brief details for your email.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        chosen_tone = tone.value if tone else "Formal"

        try:
            draft = await self.bot.gemini.draft_faculty_email(
                faculty_name=faculty_name.strip(),
                course=course.strip(),
                purpose=purpose.value,
                details=details.strip(),
                tone=chosen_tone,
            )
        except PrivacyViolationError as exc:
            await interaction.followup.send(f"Privacy protection: {exc}", ephemeral=True)
            return
        except Exception as exc:
            logger.exception("Error drafting faculty email")
            await self.bot.owner_notifier.notify_problem(
                source="/email",
                summary="Gemini error while drafting a faculty email.",
                user=interaction.user,
                guild_name=interaction.guild.name if interaction.guild else None,
                channel_name=getattr(interaction.channel, "name", None),
                exc=exc,
            )
            await interaction.followup.send(
                "Sorry, I couldn't generate that email draft right now—I've notified my creator to check it.",
                ephemeral=True,
            )
            return

        safe_subject = draft.subject.replace("`", "'")[:250]
        embed = discord.Embed(title="Faculty Email Draft", color=AIUB_BLUE)
        embed.add_field(name="Subject", value=f"`{safe_subject}`", inline=False)

        for idx, chunk in enumerate(_split_field_chunks(draft.body)):
            field_name = "Body" if idx == 0 else f"Body (part {idx + 1})"
            embed.add_field(name=field_name, value=chunk, inline=False)

        apply_aiub_branding(
            embed,
            footer_text="Fill in [Your Full Name], [Your AIUB Student ID], and [Section] before sending from your AIUB email.",
        )
        await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(EmailHelperCog(bot))

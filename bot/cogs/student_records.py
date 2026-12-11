"""Private, opt-in encrypted student records (grades & class schedules) and student ID verification.

Security & privacy rules:
- Never requests AIUB Portal passwords or session cookies.
- Parses uploaded files locally in memory; original files are never saved to disk.
- Saves parsed records ONLY if the student explicitly opts in (`save_opt_in=True`).
- All stored records are encrypted at rest and accessible ONLY to the requesting Discord user.
- Academic records are NEVER sent to Gemini.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from bot.branding import AIUB_BLUE, apply_aiub_branding, truncate_lines
from bot.services.parsers import parse_grades_bytes, parse_schedule_bytes
from bot.services.privacy import normalize_student_id

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)


def _validate_cgpa(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    cleaned = raw.strip()
    try:
        val = float(cleaned)
    except ValueError as exc:
        raise ValueError("CGPA must be a number between 0.00 and 4.00.") from exc
    if not (0.0 <= val <= 4.0):
        raise ValueError("CGPA must be between 0.00 and 4.00.")
    return f"{val:.2f}"


def _build_grades_embed(
    payload: dict[str, Any],
    semester: str,
    imported_at: str,
    portal_url: str,
    saved: bool,
) -> discord.Embed:
    embed = discord.Embed(
        title=f"Your Imported Grade Report — {semester}"[:256],
        color=discord.Color.green(),
    )
    cgpa = payload.get("cgpa")
    courses = payload.get("courses", [])

    header_lines = [
        f"**Semester:** {semester}",
        f"**Last Import:** {imported_at}",
        f"**Saved Locally (Encrypted):** {'Yes (Opted In)' if saved else 'No (Session Preview Only)'}",
        f"**Official Portal:** [Check latest official records on AIUB Portal]({portal_url})",
    ]
    if cgpa:
        header_lines.insert(0, f"**Reported CGPA:** `{cgpa}`")
    embed.description = "\n".join(header_lines)

    if courses:
        lines: list[str] = []
        for c in courses[:25]:
            code = c.get("code") or ""
            title = c.get("title") or ""
            grade = c.get("grade") or "-"
            credits_str = f" ({c['credits']} cr)" if c.get("credits") else ""
            label = f"{code} — {title}".strip(" —")
            lines.append(f"• **{label}**{credits_str}: `{grade}`")
        embed.add_field(
            name=f"Courses ({len(courses)})",
            value=truncate_lines(lines, max_chars=1024),
            inline=False,
        )
    else:
        embed.add_field(
            name="Courses",
            value="No structured course rows were detected. Try uploading a CSV/Excel export or entering details manually.",
            inline=False,
        )

    apply_aiub_branding(
        embed,
        footer_text="Private view • Never shared with other users or Gemini AI • Use /delete-my-data anytime.",
        show_thumbnail=True,
    )
    return embed


def _build_schedule_embed(
    payload: dict[str, Any],
    semester: str,
    imported_at: str,
    portal_url: str,
    saved: bool,
) -> discord.Embed:
    embed = discord.Embed(
        title=f"Your Imported Class Schedule — {semester}"[:256],
        color=AIUB_BLUE,
    )
    embed.description = (
        f"**Semester:** {semester}\n"
        f"**Last Import:** {imported_at}\n"
        f"**Saved Locally (Encrypted):** {'Yes (Opted In)' if saved else 'No (Session Preview Only)'}\n"
        f"**Official Portal:** [Verify latest routine on AIUB Portal]({portal_url})"
    )

    classes = payload.get("classes", [])
    if classes:
        lines: list[str] = []
        for cls in classes[:25]:
            sec = f" [{cls['section']}]" if cls.get("section") else ""
            day_time = " ".join(p for p in (cls.get("day"), cls.get("time")) if p) or "TBA"
            room = cls.get("room") or "TBA"
            lines.append(f"• **{cls['course']}**{sec} — {day_time} | Room: `{room}`")
        embed.add_field(
            name=f"Classes ({len(classes)})",
            value=truncate_lines(lines, max_chars=1024),
            inline=False,
        )
    else:
        embed.add_field(
            name="Classes",
            value="No class entries found. Upload a CSV/XLSX/PDF routine or enter manually.",
            inline=False,
        )

    apply_aiub_branding(
        embed,
        footer_text="Private view • Never shared with other users or Gemini AI • Use /delete-my-data anytime.",
        show_thumbnail=True,
    )
    return embed


class StudentRecordsCog(commands.Cog):
    """Handles private student ID verification and opt-in encrypted grade/schedule imports."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="verify-id",
        description="Privately link your own AIUB Student ID (XX-XXXXX-X) for /seat lookups.",
    )
    @app_commands.describe(
        student_id="Your AIUB Student ID in XX-XXXXX-X format (e.g., 22-46001-1). Stored encrypted.",
    )
    async def verify_id(self, interaction: discord.Interaction, student_id: str) -> None:
        normalized = normalize_student_id(student_id)
        if not normalized:
            await interaction.response.send_message(
                "Invalid AIUB Student ID format. Please use `XX-XXXXX-X` (for example, `22-46001-1`).",
                ephemeral=True,
            )
            return

        await self.bot.db.set_verified_student(interaction.user.id, normalized)
        await interaction.response.send_message(
            f"Your AIUB Student ID (`{normalized}`) has been linked privately and stored encrypted.\n"
            "• Only you can query `/seat` for your own ID.\n"
            "• Your ID is never sent to Gemini AI.\n"
            "• You can erase it anytime with `/delete-my-data`.",
            ephemeral=True,
        )

    @app_commands.command(
        name="import-grades",
        description="Privately import your grade report (CSV/XLSX/PDF/JSON) or enter manually.",
    )
    @app_commands.describe(
        semester="Semester label (e.g., Fall 2026-27).",
        save_opt_in="Save encrypted parsed grades for /grades? Set False to preview without saving.",
        file="Optional exported grade report (.csv, .xlsx, .pdf, or .json). Parsed in memory & discarded.",
        manual_entry="Optional manual entry: one course per line as 'CODE | Title | Grade' (e.g., CSC 2211 | Algorithms | A+).",
        cgpa="Optional CGPA (0.00 to 4.00) when using manual entry.",
    )
    async def import_grades(
        self,
        interaction: discord.Interaction,
        semester: str,
        save_opt_in: bool = False,
        file: discord.Attachment | None = None,
        manual_entry: str | None = None,
        cgpa: str | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        if file is None and not (manual_entry and manual_entry.strip()):
            await interaction.followup.send(
                "Please attach a grade report file (`.csv`, `.xlsx`, `.pdf`, `.json`) or provide `manual_entry`.\n"
                f"Sign in to the official AIUB Portal yourself ({self.bot.settings.aiub_portal_url}) to export your report — "
                "this bot never asks for portal passwords or cookies.",
                ephemeral=True,
            )
            return

        try:
            validated_cgpa = _validate_cgpa(cgpa)
            if file is not None:
                if file.size > 10 * 1024 * 1024:
                    await interaction.followup.send("File is too large (max 10 MB).", ephemeral=True)
                    return
                raw_bytes = await file.read()
                try:
                    payload = parse_grades_bytes(file.filename, raw_bytes)
                finally:
                    del raw_bytes
                if validated_cgpa and not payload.get("cgpa"):
                    payload["cgpa"] = validated_cgpa
            else:
                courses: list[dict[str, str]] = []
                for line in (manual_entry or "").replace(";", "\n").splitlines():
                    parts = [p.strip() for p in line.split("|")]
                    if len(parts) >= 3 and parts[0] and parts[2]:
                        courses.append({"code": parts[0], "title": parts[1], "credits": "", "grade": parts[2]})
                    elif len(parts) == 2 and parts[0] and parts[1]:
                        courses.append({"code": parts[0], "title": "", "credits": "", "grade": parts[1]})
                payload = {"cgpa": validated_cgpa, "courses": courses}
        except Exception as exc:
            logger.exception("Failed to parse grade report")
            await interaction.followup.send(
                f"Could not parse your grade report: `{exc}`",
                ephemeral=True,
            )
            return

        if save_opt_in and not payload.get("courses") and not payload.get("cgpa"):
            await interaction.followup.send(
                "No valid courses or CGPA were found, so your existing saved grade record was **not** overwritten.\n"
                "For manual entry, use `CODE | Title | Grade` (for example: `CSC 2211 | Algorithms | A+`).",
                ephemeral=True,
            )
            return

        if save_opt_in:
            imported_at = await self.bot.db.save_student_record(
                interaction.user.id, "grades", semester.strip(), payload
            )
        else:
            imported_at = "Not saved (preview only)"

        embed = _build_grades_embed(
            payload=payload,
            semester=semester.strip(),
            imported_at=imported_at,
            portal_url=self.bot.settings.aiub_portal_url,
            saved=save_opt_in,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(
        name="import-schedule",
        description="Privately import your class schedule (CSV/XLSX/PDF/JSON) or enter manually.",
    )
    @app_commands.describe(
        semester="Semester label (e.g., Fall 2026-27).",
        save_opt_in="Save encrypted parsed schedule for /schedule? Set False to preview without saving.",
        file="Optional exported class routine (.csv, .xlsx, .pdf, or .json). Parsed in memory & discarded.",
        manual_entry="Optional manual entry: 'Course | Section | Day | Time | Room' separated by ';'.",
    )
    async def import_schedule(
        self,
        interaction: discord.Interaction,
        semester: str,
        save_opt_in: bool = False,
        file: discord.Attachment | None = None,
        manual_entry: str | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        if file is None and not (manual_entry and manual_entry.strip()):
            await interaction.followup.send(
                "Please attach a schedule file (`.csv`, `.xlsx`, `.pdf`, `.json`) or provide `manual_entry`.\n"
                f"Export your routine from the official AIUB Portal ({self.bot.settings.aiub_portal_url}) — "
                "never share portal passwords or session cookies.",
                ephemeral=True,
            )
            return

        try:
            if file is not None:
                if file.size > 10 * 1024 * 1024:
                    await interaction.followup.send("File is too large (max 10 MB).", ephemeral=True)
                    return
                raw_bytes = await file.read()
                try:
                    payload = parse_schedule_bytes(file.filename, raw_bytes)
                finally:
                    del raw_bytes
            else:
                classes: list[dict[str, str]] = []
                for entry in (manual_entry or "").replace("\n", ";").split(";"):
                    parts = [p.strip() for p in entry.split("|")]
                    if parts and parts[0]:
                        classes.append(
                            {
                                "course": parts[0],
                                "section": parts[1] if len(parts) > 1 else "",
                                "day": parts[2] if len(parts) > 2 else "",
                                "time": parts[3] if len(parts) > 3 else "",
                                "room": parts[4] if len(parts) > 4 else "",
                            }
                        )
                payload = {"classes": classes}
        except Exception as exc:
            logger.exception("Failed to parse class schedule")
            await interaction.followup.send(
                f"Could not parse your class schedule: `{exc}`",
                ephemeral=True,
            )
            return

        if save_opt_in and not payload.get("classes"):
            await interaction.followup.send(
                "No valid class entries were found, so your existing saved schedule was **not** overwritten.\n"
                "For manual entry, use `Course | Section | Day | Time | Room` separated by `;`.",
                ephemeral=True,
            )
            return

        if save_opt_in:
            imported_at = await self.bot.db.save_student_record(
                interaction.user.id, "schedule", semester.strip(), payload
            )
        else:
            imported_at = "Not saved (preview only)"

        embed = _build_schedule_embed(
            payload=payload,
            semester=semester.strip(),
            imported_at=imported_at,
            portal_url=self.bot.settings.aiub_portal_url,
            saved=save_opt_in,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(
        name="grades",
        description="Privately view your own imported grades (visible only to you).",
    )
    async def grades(self, interaction: discord.Interaction) -> None:
        record = await self.bot.db.get_student_record(interaction.user.id, "grades")
        if record is None:
            await interaction.response.send_message(
                "You do not have any saved grade records.\n"
                "Use `/import-grades` (with `save_opt_in: True`) to import your own report from "
                f"{self.bot.settings.aiub_portal_url}.",
                ephemeral=True,
            )
            return

        embed = _build_grades_embed(
            payload=record.payload,
            semester=record.semester,
            imported_at=record.imported_at,
            portal_url=self.bot.settings.aiub_portal_url,
            saved=True,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="schedule",
        description="Privately view your own imported class schedule (visible only to you).",
    )
    async def schedule(self, interaction: discord.Interaction) -> None:
        record = await self.bot.db.get_student_record(interaction.user.id, "schedule")
        if record is None:
            await interaction.response.send_message(
                "You do not have any saved class schedule.\n"
                "Use `/import-schedule` (with `save_opt_in: True`) to import your own routine from "
                f"{self.bot.settings.aiub_portal_url}.",
                ephemeral=True,
            )
            return

        embed = _build_schedule_embed(
            payload=record.payload,
            semester=record.semester,
            imported_at=record.imported_at,
            portal_url=self.bot.settings.aiub_portal_url,
            saved=True,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="delete-my-data",
        description="Permanently delete all of your saved grades, schedule, and linked student ID.",
    )
    async def delete_my_data(self, interaction: discord.Interaction) -> None:
        rec_count, ver_count = await self.bot.db.delete_all_student_data(interaction.user.id)
        await interaction.response.send_message(
            f"Your stored data has been permanently deleted ({rec_count} academic record(s), "
            f"{ver_count} linked student ID record(s)).",
            ephemeral=True,
        )


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(StudentRecordsCog(bot))

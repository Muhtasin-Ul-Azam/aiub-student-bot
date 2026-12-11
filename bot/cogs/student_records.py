"""Private, opt-in encrypted student records (grades & class schedules) and student ID verification.

Security & privacy rules:
- Never requests AIUB Portal passwords or session cookies.
- Parses uploaded files locally in memory; original files are never saved to disk.
- Saves parsed records ONLY if the student explicitly opts in (`save_opt_in=True`).
- All stored records are encrypted at rest and accessible ONLY to the requesting Discord user.
- Academic records are NEVER sent to Gemini.
"""

from __future__ import annotations

import io
import logging
import re
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from bot.branding import AIUB_BLUE, apply_aiub_branding, truncate_lines
from bot.services.parsers import parse_grades_bytes, parse_schedule_bytes
from bot.services.privacy import normalize_student_id
from bot.services.routine_image import render_routine_png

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


_DAY_ORDER: dict[str, int] = {
    "sunday": 0,
    "sun": 0,
    "monday": 1,
    "mon": 1,
    "tuesday": 2,
    "tue": 2,
    "wednesday": 3,
    "wed": 3,
    "thursday": 4,
    "thu": 4,
    "friday": 5,
    "fri": 5,
    "saturday": 6,
    "sat": 6,
}

_CANONICAL_DAY: dict[str, str] = {
    "sunday": "Sunday",
    "sun": "Sunday",
    "monday": "Monday",
    "mon": "Monday",
    "tuesday": "Tuesday",
    "tue": "Tuesday",
    "wednesday": "Wednesday",
    "wed": "Wednesday",
    "thursday": "Thursday",
    "thu": "Thursday",
    "friday": "Friday",
    "fri": "Friday",
    "saturday": "Saturday",
    "sat": "Saturday",
}

_TIME_TOKEN_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.IGNORECASE)


def _normalize_day_name(raw: str | None) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        return "Unscheduled"
    key = cleaned.lower()
    if key in _CANONICAL_DAY:
        return _CANONICAL_DAY[key]
    return cleaned


def _parse_time_range_minutes(time_str: str | None) -> tuple[int, int] | None:
    """Parse '08:00 AM - 09:30 AM' or '11:00-12:30' into (start_min, end_min) for sorting & clash checks."""
    if not time_str:
        return None
    matches = list(_TIME_TOKEN_RE.finditer(time_str))
    if not matches:
        return None

    def _to_minutes(m: re.Match[str], fallback_ampm: str | None = None) -> int:
        hour = int(m.group(1))
        minute = int(m.group(2) or "0")
        ampm = (m.group(3) or fallback_ampm or "").lower()
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        return hour * 60 + minute

    if len(matches) >= 2:
        end_ampm = (matches[1].group(3) or "").lower() or None
        start_ampm = (matches[0].group(3) or "").lower() or end_ampm
        start_m = _to_minutes(matches[0], start_ampm)
        end_m = _to_minutes(matches[1], end_ampm)
        if end_m < start_m and end_m < 12 * 60 and not matches[1].group(3):
            end_m += 12 * 60
        return (start_m, max(end_m, start_m + 30))

    start_m = _to_minutes(matches[0])
    return (start_m, start_m + 60)


def _sort_routine_classes(classes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def _key(cls: dict[str, Any]) -> tuple[int, int, str]:
        day_norm = _normalize_day_name(cls.get("day")).lower()
        day_rank = _DAY_ORDER.get(day_norm, 99)
        parsed = _parse_time_range_minutes(cls.get("time"))
        start_min = parsed[0] if parsed else 9999
        return (day_rank, start_min, (cls.get("course") or "").lower())

    return sorted(classes, key=_key)


def _find_time_conflicts(existing: list[dict[str, Any]], day: str, time_slot: str) -> list[dict[str, Any]]:
    new_range = _parse_time_range_minutes(time_slot)
    if new_range is None:
        return []
    new_start, new_end = new_range
    target_day = _normalize_day_name(day).lower()
    conflicts: list[dict[str, Any]] = []
    for cls in existing:
        if _normalize_day_name(cls.get("day")).lower() != target_day:
            continue
        rng = _parse_time_range_minutes(cls.get("time"))
        if rng is None:
            continue
        s, e = rng
        if new_start < e and s < new_end:
            conflicts.append(cls)
    return conflicts


def _build_schedule_embed(
    payload: dict[str, Any],
    semester: str,
    imported_at: str,
    portal_url: str,
    saved: bool,
) -> discord.Embed:
    embed = discord.Embed(
        title=f"Your Weekly Class Routine — {semester}"[:256],
        color=AIUB_BLUE,
    )
    embed.description = (
        f"**Semester:** {semester}\n"
        f"**Last Updated:** {imported_at}\n"
        f"**Saved Privately (Encrypted):** {'Yes' if saved else 'No (Session Preview Only)'}\n"
        f"**Tip:** Add classes one by one with `/routine-add` or remove a slot with `/routine-remove`."
    )

    classes = _sort_routine_classes(list(payload.get("classes", [])))
    if classes:
        grouped: dict[str, list[tuple[int, dict[str, Any]]]] = {}
        for idx, cls in enumerate(classes, start=1):
            day_label = _normalize_day_name(cls.get("day"))
            grouped.setdefault(day_label, []).append((idx, cls))

        for day_label, items in grouped.items():
            lines: list[str] = []
            for idx, cls in items:
                sec = f" [{cls['section']}]" if cls.get("section") else ""
                time_txt = cls.get("time") or "TBA"
                room = cls.get("room") or "TBA"
                lines.append(f"`#{idx}` **{time_txt}** — **{cls['course']}**{sec} | Room: `{room}`")
            embed.add_field(
                name=f"{day_label} ({len(items)})",
                value=truncate_lines(lines, max_chars=1024),
                inline=False,
            )
    else:
        embed.add_field(
            name="Weekly Routine",
            value="No classes added yet! Use `/routine-add` to add your first course slot, or `/import-schedule` to import a file.",
            inline=False,
        )

    apply_aiub_branding(
        embed,
        footer_text="Private view • Never shared with other users or Gemini AI • Use /delete-my-data anytime.",
        show_thumbnail=True,
    )
    return embed


def _parse_multiple_days(raw_days: str) -> list[str]:
    """Allow students to enter one day ('Sunday') or multiple ('Sun, Tue' / 'Sunday & Tuesday')."""
    parts = re.split(r"[,/&+]+|\band\b", raw_days, flags=re.IGNORECASE)
    days: list[str] = []
    for p in parts:
        cleaned = p.strip()
        if not cleaned:
            continue
        norm = _normalize_day_name(cleaned)
        if norm not in days:
            days.append(norm)
    return days or ["Sunday"]


def _group_routine_days(classes: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    ordered = _sort_routine_classes(list(classes))
    grouped: dict[str, list[dict[str, Any]]] = {}
    for cls in ordered:
        grouped.setdefault(_normalize_day_name(cls.get("day")), []).append(cls)
    return list(grouped.items())


class AddCourseModal(discord.ui.Modal, title="Add Course to Weekly Routine"):
    day_input = discord.ui.TextInput(
        label="Day(s) of Week",
        placeholder="e.g., Sunday  or  Sunday, Tuesday",
        max_length=60,
        required=True,
    )
    course_input = discord.ui.TextInput(
        label="Course Code & Name",
        placeholder="e.g., CSC 2106 - Data Structures",
        max_length=120,
        required=True,
    )
    time_input = discord.ui.TextInput(
        label="Class Time",
        placeholder="e.g., 08:00 AM - 09:30 AM",
        max_length=60,
        required=True,
    )
    room_section_input = discord.ui.TextInput(
        label="Room & Section (Optional)",
        placeholder="e.g., DN0312 | Sec B",
        max_length=80,
        required=False,
    )

    def __init__(self, builder_view: RoutineBuilderView) -> None:
        super().__init__()
        self.builder_view = builder_view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        days = _parse_multiple_days(str(self.day_input.value))
        course = str(self.course_input.value).strip()[:120]
        time_slot = str(self.time_input.value).strip()[:60]
        raw_rs = str(self.room_section_input.value or "").strip()

        room = "TBA"
        section = ""
        if raw_rs:
            if "|" in raw_rs:
                left, right = raw_rs.split("|", 1)
                room = left.strip()[:60] or "TBA"
                section = right.strip().removeprefix("Sec").removeprefix("sec").strip()[:20]
            else:
                room = raw_rs[:60]

        existing = await self.builder_view.bot.db.get_student_record(interaction.user.id, "schedule")
        classes: list[dict[str, Any]] = list(existing.payload.get("classes", [])) if existing else []
        sem = self.builder_view.semester or (existing.semester if existing else "Current Semester")

        if len(classes) + len(days) > 40:
            await interaction.response.send_message(
                "Routine limit is 40 class slots. Click **Clear All** or **Remove Last** first.",
                ephemeral=True,
            )
            return

        all_conflicts: list[str] = []
        for d in days:
            clashes = _find_time_conflicts(classes, d, time_slot)
            for c in clashes[:2]:
                all_conflicts.append(f"{d}: **{c['course']}** (`{c.get('time', 'TBA')}`)")
            classes.append(
                {
                    "course": course,
                    "section": section,
                    "day": d,
                    "time": time_slot,
                    "room": room,
                }
            )

        classes = _sort_routine_classes(classes)
        payload = {"classes": classes, "source": "routine_builder"}
        updated_at = await self.builder_view.bot.db.save_student_record(
            discord_user_id=interaction.user.id,
            record_type="schedule",
            semester=sem,
            payload=payload,
        )
        embed = _build_schedule_embed(
            payload=payload,
            semester=sem,
            imported_at=updated_at,
            portal_url=self.builder_view.bot.settings.aiub_portal_url,
            saved=True,
        )
        status = f"Added **{course}** ({', '.join(days)} • `{time_slot}`). Add another course or click **OK — Get Routine Image**!"
        if all_conflicts:
            status += "\n⚠️ **Time Clash:** " + "; ".join(all_conflicts)

        await interaction.response.edit_message(content=status, embed=embed, view=self.builder_view)


class RoutineBuilderView(discord.ui.View):
    """Interactive weekly routine builder: Add Course -> Add Course -> OK (PNG Image)."""

    def __init__(self, bot: AIUBStudentBot, owner_id: int, semester: str) -> None:
        super().__init__(timeout=900)
        self.bot = bot
        self.owner_id = owner_id
        self.semester = semester

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Run `/routine` yourself to build your own private weekly routine!",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Add Course", emoji="➕", style=discord.ButtonStyle.primary)
    async def add_course_btn(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        await interaction.response.send_modal(AddCourseModal(self))

    @discord.ui.button(label="OK — Get Routine Image", emoji="✅", style=discord.ButtonStyle.success)
    async def ok_generate_btn(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        record = await self.bot.db.get_student_record(interaction.user.id, "schedule")
        classes = list(record.payload.get("classes", [])) if record else []
        if not classes:
            await interaction.response.send_message(
                "Add at least one course with **➕ Add Course** before clicking **OK**!",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        sem = (record.semester if record else self.semester) or "Current Semester"
        grouped = _group_routine_days(classes)
        png_bytes = render_routine_png(
            grouped,
            semester=sem,
            student_name=interaction.user.display_name,
        )
        file = discord.File(io.BytesIO(png_bytes), filename="aiub_weekly_routine.png")
        await interaction.followup.send(
            content=f"Here is your **Weekly Class Routine ({sem})** — save or download this image anytime!",
            file=file,
            ephemeral=True,
        )

    @discord.ui.button(label="Remove Last", emoji="🗑️", style=discord.ButtonStyle.secondary)
    async def remove_last_btn(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        record = await self.bot.db.get_student_record(interaction.user.id, "schedule")
        classes = _sort_routine_classes(list(record.payload.get("classes", []))) if record else []
        if not classes:
            await interaction.response.send_message("Your routine is already empty!", ephemeral=True)
            return
        removed = classes.pop()
        sem = (record.semester if record else self.semester) or "Current Semester"
        payload = {"classes": classes, "source": "routine_builder"}
        updated_at = await self.bot.db.save_student_record(
            discord_user_id=interaction.user.id,
            record_type="schedule",
            semester=sem,
            payload=payload,
        )
        embed = _build_schedule_embed(
            payload=payload,
            semester=sem,
            imported_at=updated_at,
            portal_url=self.bot.settings.aiub_portal_url,
            saved=True,
        )
        await interaction.response.edit_message(
            content=f"Removed **{removed['course']}** ({removed.get('day', '')} `{removed.get('time', '')}`).",
            embed=embed,
            view=self,
        )

    @discord.ui.button(label="Clear All", emoji="🔄", style=discord.ButtonStyle.danger)
    async def clear_all_btn(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        sem = self.semester or "Current Semester"
        payload = {"classes": [], "source": "routine_builder"}
        updated_at = await self.bot.db.save_student_record(
            discord_user_id=interaction.user.id,
            record_type="schedule",
            semester=sem,
            payload=payload,
        )
        embed = _build_schedule_embed(
            payload=payload,
            semester=sem,
            imported_at=updated_at,
            portal_url=self.bot.settings.aiub_portal_url,
            saved=True,
        )
        await interaction.response.edit_message(
            content="Cleared your routine! Click **➕ Add Course** to start building fresh.",
            embed=embed,
            view=self,
        )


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
        name="routine",
        description="Build your weekly routine step-by-step and click OK to get it as a PNG image!",
    )
    @app_commands.describe(
        semester="Optional semester label (e.g., Spring 2025-26).",
    )
    async def routine(
        self,
        interaction: discord.Interaction,
        semester: str | None = None,
    ) -> None:
        record = await self.bot.db.get_student_record(interaction.user.id, "schedule")
        sem = (semester or (record.semester if record else "") or "Current Semester").strip()
        payload = record.payload if record else {"classes": []}
        updated_at = record.imported_at if record else "Not saved yet"

        embed = _build_schedule_embed(
            payload=payload,
            semester=sem,
            imported_at=updated_at,
            portal_url=self.bot.settings.aiub_portal_url,
            saved=bool(record),
        )
        view = RoutineBuilderView(self.bot, owner_id=interaction.user.id, semester=sem)
        await interaction.response.send_message(
            content="Click **➕ Add Course** to add each course & time, then click **✅ OK — Get Routine Image** to download your full weekly routine as a PNG!",
            embed=embed,
            view=view,
            ephemeral=True,
        )

    @app_commands.command(
        name="routine-add",
        description="Build your weekly class routine one course at a time (private & encrypted).",
    )
    @app_commands.describe(
        day="Day of the week for this class.",
        course="Course code and name (e.g., CSC 2106 Data Structures).",
        time_slot="Start and end time (e.g., 08:00 AM - 09:30 AM or 11:00 - 12:30).",
        room="Optional room or lab (e.g., DN0312 or Annex 3 - 3201).",
        section="Optional section (e.g., B).",
        semester="Optional semester name (keeps your current semester if omitted).",
    )
    @app_commands.choices(
        day=[
            app_commands.Choice(name="Sunday", value="Sunday"),
            app_commands.Choice(name="Monday", value="Monday"),
            app_commands.Choice(name="Tuesday", value="Tuesday"),
            app_commands.Choice(name="Wednesday", value="Wednesday"),
            app_commands.Choice(name="Thursday", value="Thursday"),
            app_commands.Choice(name="Saturday", value="Saturday"),
        ]
    )
    async def routine_add(
        self,
        interaction: discord.Interaction,
        day: app_commands.Choice[str],
        course: str,
        time_slot: str,
        room: str | None = None,
        section: str | None = None,
        semester: str | None = None,
    ) -> None:
        existing = await self.bot.db.get_student_record(interaction.user.id, "schedule")
        classes: list[dict[str, Any]] = list(existing.payload.get("classes", [])) if existing else []
        sem = (semester or (existing.semester if existing else "") or "Current Semester").strip()

        if len(classes) >= 40:
            await interaction.response.send_message(
                "You already have 40 class slots in your routine. Remove old slots with `/routine-remove` first.",
                ephemeral=True,
            )
            return

        conflicts = _find_time_conflicts(classes, day.value, time_slot.strip())
        new_entry = {
            "course": course.strip()[:120],
            "section": (section or "").strip()[:20],
            "day": day.value,
            "time": time_slot.strip()[:60],
            "room": (room or "TBA").strip()[:60],
        }
        classes.append(new_entry)
        classes = _sort_routine_classes(classes)

        payload = {"classes": classes, "source": "routine_builder"}
        updated_at = await self.bot.db.save_student_record(
            discord_user_id=interaction.user.id,
            record_type="schedule",
            semester=sem,
            payload=payload,
        )

        embed = _build_schedule_embed(
            payload=payload,
            semester=sem,
            imported_at=updated_at,
            portal_url=self.bot.settings.aiub_portal_url,
            saved=True,
        )
        notice = f"Added **{new_entry['course']}** ({day.value}, `{new_entry['time']}`) to your weekly routine!"
        if conflicts:
            conflict_names = ", ".join(f"**{c['course']}** (`{c.get('time', 'TBA')}`)" for c in conflicts[:3])
            notice += f"\n⚠️ **Time Clash Detected on {day.value}:** overlaps with {conflict_names}. Use `/routine-remove` if you want to fix it."

        await interaction.response.send_message(content=notice, embed=embed, ephemeral=True)

    @app_commands.command(
        name="routine-remove",
        description="Remove a class slot from your weekly routine (or clear all slots).",
    )
    @app_commands.describe(
        slot_number="Slot number shown in /schedule (e.g., 1, 2, 3).",
        clear_all="Set True to clear your entire weekly routine and start fresh.",
    )
    async def routine_remove(
        self,
        interaction: discord.Interaction,
        slot_number: int | None = None,
        clear_all: bool = False,
    ) -> None:
        existing = await self.bot.db.get_student_record(interaction.user.id, "schedule")
        if existing is None or not existing.payload.get("classes"):
            await interaction.response.send_message(
                "Your weekly routine is already empty! Use `/routine-add` to start building it.",
                ephemeral=True,
            )
            return

        classes = _sort_routine_classes(list(existing.payload.get("classes", [])))
        if clear_all:
            payload = {"classes": [], "source": "routine_builder"}
            await self.bot.db.save_student_record(
                discord_user_id=interaction.user.id,
                record_type="schedule",
                semester=existing.semester,
                payload=payload,
            )
            await interaction.response.send_message(
                f"Cleared all **{len(classes)}** class slot(s) from your weekly routine. Start fresh anytime with `/routine-add`!",
                ephemeral=True,
            )
            return

        if slot_number is None or slot_number < 1 or slot_number > len(classes):
            await interaction.response.send_message(
                f"Please enter a valid `slot_number` between `1` and `{len(classes)}` (check numbers with `/schedule`), or set `clear_all: True`.",
                ephemeral=True,
            )
            return

        removed = classes.pop(slot_number - 1)
        payload = {"classes": classes, "source": "routine_builder"}
        updated_at = await self.bot.db.save_student_record(
            discord_user_id=interaction.user.id,
            record_type="schedule",
            semester=existing.semester,
            payload=payload,
        )
        embed = _build_schedule_embed(
            payload=payload,
            semester=existing.semester,
            imported_at=updated_at,
            portal_url=self.bot.settings.aiub_portal_url,
            saved=True,
        )
        await interaction.response.send_message(
            content=f"Removed **#{slot_number} — {removed['course']}** ({removed.get('day', '')} `{removed.get('time', '')}`).",
            embed=embed,
            ephemeral=True,
        )

    @app_commands.command(
        name="schedule",
        description="Privately view your weekly class routine (visible only to you).",
    )
    async def schedule(self, interaction: discord.Interaction) -> None:
        record = await self.bot.db.get_student_record(interaction.user.id, "schedule")
        if record is None or not record.payload.get("classes"):
            await interaction.response.send_message(
                "You do not have any saved classes yet.\n"
                "Build your weekly routine one course at a time with `/routine-add`, or import a file with `/import-schedule`!",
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
        view = RoutineBuilderView(self.bot, owner_id=interaction.user.id, semester=record.semester)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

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

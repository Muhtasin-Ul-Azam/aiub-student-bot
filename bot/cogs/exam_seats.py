"""Exam seat plan lookup, authorized upload, and admin approval workflow."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.branding import AIUB_BLUE, apply_aiub_branding
from bot.services.parsers import parse_seat_plan_bytes

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)


def _is_admin(interaction: discord.Interaction, bot: AIUBStudentBot) -> bool:
    if isinstance(interaction.user, discord.Member):
        if interaction.user.guild_permissions.manage_guild or interaction.user.guild_permissions.administrator:
            return True
        user_roles = {r.id for r in interaction.user.roles}
        if user_roles & bot.settings.admin_role_ids:
            return True
    return False


def _is_admin_or_cr(interaction: discord.Interaction, bot: AIUBStudentBot) -> bool:
    if _is_admin(interaction, bot):
        return True
    if isinstance(interaction.user, discord.Member):
        user_roles = {r.id for r in interaction.user.roles}
        if user_roles & bot.settings.cr_role_ids:
            return True
    return False


def _validate_optional_url(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip()
    if not cleaned.lower().startswith(("http://", "https://")):
        raise ValueError("`notice_url` must start with `https://` or `http://`.")
    return cleaned


class ExamSeatsCog(commands.Cog):
    """Handles midterm, final, and special exam seat plan lookup and management."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="seat",
        description="Privately check your own official exam seat assignments (midterm/final/special).",
    )
    @app_commands.describe(exam_type="Optional filter: Midterm, Final, or Special.")
    @app_commands.choices(
        exam_type=[
            app_commands.Choice(name="All Published Exams", value="all"),
            app_commands.Choice(name="Midterm", value="Midterm"),
            app_commands.Choice(name="Final", value="Final"),
            app_commands.Choice(name="Special", value="Special"),
        ]
    )
    async def seat(
        self,
        interaction: discord.Interaction,
        exam_type: app_commands.Choice[str] | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        student_id = await self.bot.db.get_verified_student_id(interaction.user.id)
        if not student_id:
            await interaction.followup.send(
                "Please link your own AIUB Student ID first using `/verify-id`.\n"
                "For student privacy, `/seat` only displays exam assignments for your own verified ID.",
                ephemeral=True,
            )
            return

        filter_type = None if (exam_type is None or exam_type.value == "all") else exam_type.value
        assignments = await self.bot.db.find_seat_assignments(student_id, exam_type=filter_type)

        if not assignments:
            embed = discord.Embed(
                title="No Confirmed Exam Seat Assignment Found",
                color=discord.Color.orange(),
                description=(
                    f"No confirmed published seat assignment matched your verified ID (`{student_id}`)"
                    + (f" for **{filter_type}**" if filter_type else "")
                    + ".\n\n"
                    "**What to do next:**\n"
                    f"• Check the official AIUB Noticeboard: {self.bot.settings.aiub_notices_url}\n"
                    f"• Check your AIUB Student Portal: {self.bot.settings.aiub_portal_url}\n"
                    "• Contact the **AIUB Exam Control Room** (Office of the Controller of Examinations) "
                    "with your AIUB Student ID card and registration slip."
                ),
            )
            apply_aiub_branding(
                embed,
                footer_text="Private reply • Only confirmed official plans are shown.",
                show_thumbnail=True,
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        embed = discord.Embed(
            title=f"Your Exam Seat Assignments (`{student_id}`)",
            color=AIUB_BLUE,
        )
        total_chars = len(embed.title or "")
        shown = 0
        for item in assignments:
            details = [
                f"**Exam:** {item.semester} — {item.exam_type}",
                f"**Date:** {item.exam_date} | **Time Slot:** {item.time_slot}",
                f"**Building:** {item.building} | **Room:** `{item.room}`",
            ]
            # Show seat number ONLY when the official plan explicitly lists one
            if item.seat_number:
                details.append(f"**Seat Number:** `{item.seat_number}`")
            details.append(f"**Source:** {item.source} (Rev: {item.revision_date})")
            if item.notice_url:
                details.append(f"**Official Notice:** [View Notice]({item.notice_url})")

            field_name = item.course[:256]
            field_val = "\n".join(details)[:1024]
            if shown >= 20 or (total_chars + len(field_name) + len(field_val)) > 5400:
                break
            embed.add_field(name=field_name, value=field_val, inline=False)
            total_chars += len(field_name) + len(field_val)
            shown += 1

        footer = "Private reply • Always confirm room changes on the official AIUB noticeboard."
        if shown < len(assignments):
            footer = f"Showing {shown} of {len(assignments)} assignments • Use exam_type filter to narrow."
        apply_aiub_branding(embed, footer_text=footer, show_thumbnail=True)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(
        name="seat-upload",
        description="[Admin/CR] Upload an official exam seat plan (PDF, XLSX, or CSV).",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(
        file="Official exam seat plan file (.pdf, .xlsx, or .csv).",
        semester="Semester name (e.g., Fall 2026-27).",
        exam_type="Exam type.",
        source="Source description (e.g., AIUB Noticeboard / Department Office).",
        revision_date="Official revision date (e.g., 2026-10-15).",
        notice_url="Optional link to the official AIUB notice (must start with https://).",
    )
    @app_commands.choices(
        exam_type=[
            app_commands.Choice(name="Midterm", value="Midterm"),
            app_commands.Choice(name="Final", value="Final"),
            app_commands.Choice(name="Special", value="Special"),
        ]
    )
    async def seat_upload(
        self,
        interaction: discord.Interaction,
        file: discord.Attachment,
        semester: str,
        exam_type: app_commands.Choice[str],
        source: str,
        revision_date: str,
        notice_url: str | None = None,
    ) -> None:
        if not _is_admin_or_cr(interaction, self.bot):
            await interaction.response.send_message(
                "Only authorized Admins or Class Representatives (CRs) can upload exam seat plans.",
                ephemeral=True,
            )
            return

        try:
            validated_url = _validate_optional_url(notice_url)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        if file.size > 15 * 1024 * 1024:
            await interaction.followup.send("File exceeds maximum allowed size (15 MB).", ephemeral=True)
            return

        raw_bytes = await file.read()
        try:
            rows = parse_seat_plan_bytes(file.filename, raw_bytes)
        except Exception as exc:
            logger.exception("Failed to parse uploaded seat plan")
            await interaction.followup.send(f"Could not parse seat plan file: `{exc}`", ephemeral=True)
            return
        finally:
            del raw_bytes

        if not rows:
            await interaction.followup.send(
                "No seat plan rows could be extracted from that file. Please verify the file format.",
                ephemeral=True,
            )
            return

        force_pending = not _is_admin(interaction, self.bot)
        plan_id, status, notes = await self.bot.db.create_seat_plan(
            semester=semester.strip(),
            exam_type=exam_type.value,
            source=source.strip(),
            revision_date=revision_date.strip(),
            rows=rows,
            uploaded_by=interaction.user.id,
            notice_url=validated_url,
            force_pending=force_pending,
        )

        ambiguous_count = sum(1 for r in rows if r.get("is_ambiguous"))
        summary = (
            f"**Seat Plan #{plan_id} Imported**\n"
            f"• **Semester / Exam:** {semester} — {exam_type.value}\n"
            f"• **Source:** {source} (Rev: {revision_date})\n"
            f"• **Parsed Rows:** {len(rows)} ({ambiguous_count} ambiguous)\n"
            f"• **Status:** `{status}`"
        )
        if notes:
            summary += "\n• **Review Notes:** " + " ".join(notes)
        if status == "pending_review":
            summary += (
                f"\n\nAn Admin must approve this plan with `/seat-approve plan_id:{plan_id}` "
                f"(or reject it with `/seat-delete plan_id:{plan_id}`) before students can see it."
            )

        await interaction.followup.send(summary, ephemeral=True)

    @app_commands.command(
        name="seat-plans",
        description="[Admin/CR] List published and pending exam seat plans.",
    )
    @app_commands.default_permissions(manage_guild=True)
    async def seat_plans(self, interaction: discord.Interaction) -> None:
        if not _is_admin_or_cr(interaction, self.bot):
            await interaction.response.send_message(
                "Only authorized Admins or Class Representatives can view seat plan management metadata.",
                ephemeral=True,
            )
            return

        plans = await self.bot.db.list_seat_plans()
        if not plans:
            await interaction.response.send_message("No exam seat plans have been imported yet.", ephemeral=True)
            return

        embed = discord.Embed(title="Exam Seat Plans", color=AIUB_BLUE)
        for p in plans[:10]:
            val = f"Status: `{p.status}` | Source: {p.source} | Rev: {p.revision_date}"
            if p.conflict_notes:
                val += f"\nNotes: {p.conflict_notes}"
            embed.add_field(
                name=f"#{p.id} — {p.semester} ({p.exam_type})"[:256],
                value=val[:1024],
                inline=False,
            )
        apply_aiub_branding(embed, footer_text="Use /seat-approve or /seat-delete to manage pending plans.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="seat-approve",
        description="[Admin] Approve a pending exam seat plan and archive older conflicting revisions.",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(plan_id="The ID of the pending seat plan from /seat-plans.")
    async def seat_approve(self, interaction: discord.Interaction, plan_id: int) -> None:
        if not _is_admin(interaction, self.bot):
            await interaction.response.send_message(
                "Only authorized Admins can approve and publish pending seat plans.",
                ephemeral=True,
            )
            return

        approved = await self.bot.db.approve_seat_plan(plan_id)
        if approved is None:
            await interaction.response.send_message(f"Seat plan `#{plan_id}` was not found.", ephemeral=True)
            return

        await interaction.response.send_message(
            f"Seat plan `#{approved.id}` (**{approved.semester} — {approved.exam_type}**, Rev: {approved.revision_date}) "
            "is now **published**. Any older conflicting revisions for the same semester/exam have been archived.",
            ephemeral=True,
        )

    @app_commands.command(
        name="seat-delete",
        description="[Admin] Reject or delete a seat plan and all of its assignments.",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(plan_id="The ID of the seat plan to delete.")
    async def seat_delete(self, interaction: discord.Interaction, plan_id: int) -> None:
        if not _is_admin(interaction, self.bot):
            await interaction.response.send_message(
                "Only authorized Admins can delete exam seat plans.",
                ephemeral=True,
            )
            return

        deleted = await self.bot.db.delete_seat_plan(plan_id)
        if not deleted:
            await interaction.response.send_message(f"Seat plan `#{plan_id}` was not found.", ephemeral=True)
            return

        await interaction.response.send_message(
            f"Seat plan `#{plan_id}` and all of its rows have been permanently deleted.",
            ephemeral=True,
        )


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(ExamSeatsCog(bot))

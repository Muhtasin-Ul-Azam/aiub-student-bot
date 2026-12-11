"""AI conversation and step-by-step CSE/math tutoring commands."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.services.gemini_service import PrivacyViolationError

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)")


def chunk_markdown(text: str, limit: int = 1900) -> list[str]:
    """Split long Discord responses cleanly while preserving fenced code blocks."""
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    remaining = text
    open_lang: str | None = None

    while remaining:
        prefix = f"```{open_lang}\n" if open_lang is not None else ""
        # Reserve room for closing fence if needed
        effective_limit = max(200, limit - len(prefix) - 5)

        if len(remaining) <= effective_limit:
            chunk_body = remaining
            remaining = ""
        else:
            split_at = remaining.rfind("\n", 0, effective_limit)
            if split_at <= 0:
                split_at = remaining.rfind(" ", 0, effective_limit)
            if split_at <= 0:
                split_at = effective_limit
            chunk_body = remaining[:split_at].rstrip()
            remaining = remaining[split_at:].lstrip()

        full_chunk = prefix + chunk_body

        # Track whether a code fence is left unclosed at the end of this chunk
        state: str | None = None
        for match in _FENCE_RE.finditer(full_chunk):
            if state is None:
                state = match.group(1) or ""
            else:
                state = None

        if state is not None:
            full_chunk += "\n```"
            open_lang = state
        else:
            open_lang = None

        chunks.append(full_chunk)

    return chunks


class AITutorCog(commands.Cog):
    """Conversational AI and step-by-step CSE/math tutoring powered by Gemini."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot

    @app_commands.command(name="ask", description="Ask any academic, analytical, programming, or general AIUB question.")
    @app_commands.describe(
        question="Your question (do not include your student ID, grades, or portal password).",
        private="Reply only to you (default: False).",
    )
    async def ask(
        self,
        interaction: discord.Interaction,
        question: str,
        private: bool = False,
    ) -> None:
        cleaned = question.strip()
        if not cleaned:
            await interaction.response.send_message("Please enter a question.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=private, thinking=True)
        try:
            aiub_ctx = await self.bot.knowledge.build_context_for_query(cleaned)
            answer = await self.bot.gemini.ask_tutor(
                question=cleaned,
                step_by_step=False,
                aiub_context=aiub_ctx,
            )
        except PrivacyViolationError as exc:
            await interaction.followup.send(f"Privacy protection: {exc}", ephemeral=True)
            return
        except Exception as exc:
            logger.exception("Error during /ask Gemini call")
            await self.bot.owner_notifier.notify_problem(
                source="/ask",
                summary="Gemini error while answering a student's /ask question.",
                user=interaction.user,
                guild_name=interaction.guild.name if interaction.guild else None,
                channel_name=getattr(interaction.channel, "name", None),
                exc=exc,
            )
            await interaction.followup.send(
                "Oof, my AI tutor brain just glitched! I've already alerted my creator—try again in a moment.",
                ephemeral=True,
            )
            return

        for chunk in chunk_markdown(answer):
            await interaction.followup.send(chunk, ephemeral=private)

    @app_commands.command(
        name="tutor",
        description="Get step-by-step help with AIUB coursework: CSE, math, engineering, business, arts & more.",
    )
    @app_commands.describe(
        topic="Subject area (e.g., CSE/Programming, Math, Engineering, Business, Law/Arts, Science).",
        problem="Describe the problem or concept you want explained step by step.",
        private="Reply only to you (default: False).",
    )
    @app_commands.choices(
        topic=[
            app_commands.Choice(name="CSE, Programming & Algorithms", value="Computer Science, Programming, Data Structures & Algorithms"),
            app_commands.Choice(name="Math, Calculus & Statistics", value="University Math (Calculus, Discrete Math, Linear Algebra, Statistics)"),
            app_commands.Choice(name="Engineering (EEE / CoE / IPE / Arch)", value="Engineering (EEE, Computer Engineering, IPE, Architecture)"),
            app_commands.Choice(name="Business, Finance & Accounting (FBA)", value="Business Administration, Accounting, Finance & Economics"),
            app_commands.Choice(name="Arts, Law & Social Sciences (FASS)", value="Arts, Law, English, Media & Social Sciences"),
            app_commands.Choice(name="Health & Life Sciences (FHLS)", value="Pharmacy, Microbiology & Health Sciences"),
            app_commands.Choice(name="General Academic / Theory / Analytical", value="General University Theory & Analytical Problem Solving"),
        ]
    )
    async def tutor(
        self,
        interaction: discord.Interaction,
        topic: app_commands.Choice[str],
        problem: str,
        private: bool = False,
    ) -> None:
        cleaned = problem.strip()
        if not cleaned:
            await interaction.response.send_message("Please describe the problem you want help with.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=private, thinking=True)
        try:
            aiub_ctx = await self.bot.knowledge.build_context_for_query(cleaned)
            answer = await self.bot.gemini.ask_tutor(
                question=cleaned,
                topic=topic.value,
                step_by_step=True,
                aiub_context=aiub_ctx,
            )
        except PrivacyViolationError as exc:
            await interaction.followup.send(f"Privacy protection: {exc}", ephemeral=True)
            return
        except Exception as exc:
            logger.exception("Error during /tutor Gemini call")
            await self.bot.owner_notifier.notify_problem(
                source="/tutor",
                summary="Gemini error while generating a /tutor walkthrough.",
                user=interaction.user,
                guild_name=interaction.guild.name if interaction.guild else None,
                channel_name=getattr(interaction.channel, "name", None),
                exc=exc,
            )
            await interaction.followup.send(
                "Oops, I hit a snag building that walkthrough! I've notified my creator—please try again shortly.",
                ephemeral=True,
            )
            return

        header = f"**AIUB Student Step-by-Step Tutor — {topic.name}**\n"
        for chunk in chunk_markdown(header + answer):
            await interaction.followup.send(chunk, ephemeral=private)


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(AITutorCog(bot))

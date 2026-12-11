"""Discord banner and event graphic generation with per-user daily usage limits."""

from __future__ import annotations

import io
import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.branding import AIUB_BLUE, apply_aiub_branding
from bot.services.gemini_service import PrivacyViolationError
from bot.services.privacy import check_ai_prompt_privacy

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)


class BannerCog(commands.Cog):
    """Generates Discord banners and CSE event graphics via Gemini image models."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="banner",
        description="Generate a Discord banner or AIUB club/event graphic (daily usage limit applies).",
    )
    @app_commands.describe(
        prompt="Describe the banner or event graphic (style, colors, theme — no personal student info).",
        aspect_ratio="Image aspect ratio (16:9 recommended for Discord banners).",
    )
    @app_commands.choices(
        aspect_ratio=[
            app_commands.Choice(name="16:9 (Discord Banner / Wide)", value="16:9"),
            app_commands.Choice(name="1:1 (Square Event Graphic)", value="1:1"),
            app_commands.Choice(name="4:3 (Presentation / Poster)", value="4:3"),
            app_commands.Choice(name="9:16 (Vertical Story / Poster)", value="9:16"),
        ]
    )
    async def banner(
        self,
        interaction: discord.Interaction,
        prompt: str,
        aspect_ratio: app_commands.Choice[str] | None = None,
    ) -> None:
        cleaned_prompt = prompt.strip()
        if not cleaned_prompt:
            await interaction.response.send_message("Please provide a banner description.", ephemeral=True)
            return

        # Enforce privacy BEFORE consuming daily quota
        privacy = check_ai_prompt_privacy(cleaned_prompt)
        if not privacy.allowed:
            await interaction.response.send_message(f"Privacy protection: {privacy.reason}", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)

        ratio = aspect_ratio.value if aspect_ratio else "16:9"
        allowed, used, limit = await self.bot.db.check_and_increment_image_usage(
            interaction.user.id,
            self.bot.settings.image_gen_daily_limit,
        )
        if not allowed:
            await interaction.followup.send(
                f"You have reached today's image generation limit (**{used}/{limit}** UTC). "
                "Please try again tomorrow.",
                ephemeral=True,
            )
            return

        try:
            image_bytes = await self.bot.gemini.generate_banner(prompt=cleaned_prompt, aspect_ratio=ratio)
        except PrivacyViolationError as exc:
            await self.bot.db.decrement_image_usage(interaction.user.id)
            await interaction.followup.send(f"Privacy protection: {exc}", ephemeral=True)
            return
        except Exception as exc:
            await self.bot.db.decrement_image_usage(interaction.user.id)
            logger.exception("Error generating banner image (quota rolled back)")
            err_text = str(exc)
            is_quota = "429" in err_text or "RESOURCE_EXHAUSTED" in err_text
            await self.bot.owner_notifier.notify_problem(
                source="/banner",
                summary=(
                    "Gemini image generation hit API quota limit (429 RESOURCE_EXHAUSTED). "
                    "Enable billing on Google AI Studio or switch GEMINI_IMAGE_MODEL."
                    if is_quota
                    else "Banner image generation failed (student quota was rolled back)."
                ),
                user=interaction.user,
                guild_name=interaction.guild.name if interaction.guild else None,
                channel_name=getattr(interaction.channel, "name", None),
                exc=exc,
            )
            if is_quota:
                await interaction.followup.send(
                    "Image generation is temporarily unavailable because the Gemini API image quota is exhausted "
                    "(your daily limit was not deducted, and I notified the bot creator).",
                    ephemeral=True,
                )
            else:
                await interaction.followup.send(
                    "Sorry, banner generation failed (your daily quota was not deducted, and I notified my creator). "
                    "Check that `GEMINI_IMAGE_MODEL` is valid and enabled for your API key.",
                    ephemeral=True,
                )
            return

        file = discord.File(io.BytesIO(image_bytes), filename="aiub_student_banner.png")
        embed = discord.Embed(
            title="Generated Banner / Event Graphic",
            description=f"**Prompt:** {cleaned_prompt[:300]}\n**Aspect Ratio:** `{ratio}`",
            color=AIUB_BLUE,
        )
        embed.set_image(url="attachment://aiub_student_banner.png")
        apply_aiub_branding(
            embed,
            footer_text=f"Model: {self.bot.settings.gemini_image_model} • Daily usage: {used}/{limit}",
        )
        await interaction.followup.send(embed=embed, file=file)


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(BannerCog(bot))

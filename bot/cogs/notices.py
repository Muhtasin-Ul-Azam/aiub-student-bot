"""AIUB official noticeboard monitor and AIUB applications/forms finder."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.branding import AIUB_BLUE, apply_aiub_branding, truncate_lines
from bot.services.aiub_scraper import detect_exam_metadata
from bot.services.parsers import parse_seat_plan_bytes

if TYPE_CHECKING:
    from bot.main import AIUBCSEBot

logger = logging.getLogger(__name__)


class NoticesCog(commands.Cog):
    """Monitors AIUB official notices and helps students find AIUB applications/forms."""

    def __init__(self, bot: AIUBCSEBot) -> None:
        self.bot = bot
        self._applications: list[dict[str, Any]] = self._load_applications()
        self.poll_notices.change_interval(minutes=bot.settings.notice_poll_interval_minutes)

    def _load_applications(self) -> list[dict[str, Any]]:
        path = self.bot.settings.applications_path
        if not path.exists():
            return []
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    async def cog_load(self) -> None:
        self.poll_notices.start()

    async def cog_unload(self) -> None:
        self.poll_notices.cancel()

    @tasks.loop(minutes=30)
    async def poll_notices(self) -> None:
        """Periodically check AIUB's official noticeboard for new notices and exam seat plans."""
        try:
            already_seeded = await self.bot.db.has_cached_notices()
            fetched = await self.bot.scraper.fetch_notices(limit=20)
            new_notices = await self.bot.db.upsert_notices(fetched)
        except Exception:
            logger.exception("Failed to poll AIUB noticeboard")
            return

        if not new_notices:
            return

        # Attempt automatic import for newly posted exam seat plan notices
        for notice in new_notices:
            if notice.get("is_seat_plan"):
                await self._try_auto_import_seat_plan(notice)

        # Avoid spamming historical notices on the very first seed run
        if not already_seeded:
            logger.info("Seeded %d initial notices silently.", len(new_notices))
            return

        subs = await self.bot.db.get_notice_subscriptions()
        if not subs:
            return

        for _, channel_id in subs:
            channel = self.bot.get_channel(channel_id)
            if not isinstance(channel, discord.TextChannel):
                continue
            for notice in new_notices[:5]:
                embed = discord.Embed(
                    title=notice["title"][:256],
                    url=notice["url"],
                    color=discord.Color.gold() if notice.get("is_seat_plan") else AIUB_BLUE,
                )
                embed.add_field(name="Category", value=notice.get("category", "AIUB Notice"), inline=True)
                embed.add_field(name="Date", value=notice.get("published_date", "Official Notice"), inline=True)
                apply_aiub_branding(embed, footer_text="Official AIUB Noticeboard", show_thumbnail=True)
                try:
                    await channel.send(embed=embed)
                except discord.HTTPException:
                    logger.warning("Could not post notice to channel %s", channel_id)

    @poll_notices.before_loop
    async def before_poll_notices(self) -> None:
        await self.bot.wait_until_ready()

    async def _try_auto_import_seat_plan(self, notice: dict[str, Any]) -> None:
        """Auto-import downloadable PDF/XLSX/CSV seat plans from an official notice."""
        try:
            attachments = await self.bot.scraper.find_downloadable_attachments(notice["url"])
            if not attachments:
                return
            semester, exam_type = detect_exam_metadata(notice["title"])
            for filename, file_url in attachments:
                raw_bytes = await self.bot.scraper.download_bytes(file_url)
                rows = parse_seat_plan_bytes(filename, raw_bytes)
                if not rows:
                    continue
                plan_id, status, notes = await self.bot.db.create_seat_plan(
                    semester=semester,
                    exam_type=exam_type,
                    source=f"Official AIUB Noticeboard ({filename})",
                    revision_date=notice.get("published_date") or "Auto-fetched",
                    rows=rows,
                    uploaded_by=None,
                    notice_url=notice["url"],
                )
                logger.info(
                    "Auto-imported seat plan #%s (%s %s) status=%s notes=%s",
                    plan_id,
                    semester,
                    exam_type,
                    status,
                    notes,
                )
        except Exception:
            logger.exception("Auto-import failed for seat plan notice: %s", notice.get("url"))

    @app_commands.command(name="notices", description="View the latest official notices from AIUB.")
    @app_commands.describe(
        keyword="Optional keyword filter (e.g., exam, seat plan, registration, holiday).",
        refresh="Fetch live from aiub.edu right now (default: True).",
    )
    async def notices(
        self,
        interaction: discord.Interaction,
        keyword: str | None = None,
        refresh: bool = True,
    ) -> None:
        await interaction.response.defer(thinking=True)

        if refresh:
            try:
                fetched = await self.bot.scraper.fetch_notices(limit=25)
                await self.bot.db.upsert_notices(fetched)
            except Exception as exc:
                logger.exception("Live AIUB notice fetch failed; falling back to cached notices")
                await self.bot.owner_notifier.notify_problem(
                    source="/notices live refresh",
                    summary="Could not fetch live notices from aiub.edu (served cached notices).",
                    user=interaction.user,
                    guild_name=interaction.guild.name if interaction.guild else None,
                    exc=exc,
                )

        items = await self.bot.db.get_recent_notices(limit=8, keyword=keyword)
        embed = discord.Embed(
            title="Official AIUB Notices" + (f" — Filter: `{keyword}`" if keyword else ""),
            url=self.bot.settings.aiub_notices_url,
            color=AIUB_BLUE,
        )
        if not items:
            embed.description = (
                "No matching notices were found right now. "
                f"Check the official noticeboard directly: {self.bot.settings.aiub_notices_url}"
            )
        else:
            lines: list[str] = []
            for item in items:
                tag = "[Seat Plan] " if item.get("is_seat_plan") else ""
                date_str = item.get("published_date") or ""
                lines.append(f"• {tag}[{item['title']}]({item['url']}) — *{date_str}*")
            embed.description = truncate_lines(lines, max_chars=3900)

        apply_aiub_branding(
            embed,
            footer_text=f"Source: {self.bot.settings.aiub_notices_url}",
            show_thumbnail=True,
        )
        await interaction.followup.send(embed=embed)

    @app_commands.command(
        name="notices-subscribe",
        description="[Admin] Set a channel to receive automatic official AIUB notice updates.",
    )
    @app_commands.describe(channel="Text channel where new AIUB notices should be posted.")
    @app_commands.default_permissions(manage_guild=True)
    async def notices_subscribe(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return

        await self.bot.db.set_notice_subscription(interaction.guild_id, channel.id)
        await interaction.response.send_message(
            f"Subscribed {channel.mention} to automatic official AIUB noticeboard updates.",
            ephemeral=True,
        )

    @app_commands.command(
        name="applications",
        description="Find official AIUB applications, forms, portal workflows, and campus links.",
    )
    @app_commands.describe(query="Optional keyword (e.g., drop, grade review, makeup, transcript, internship, retake).")
    async def applications(
        self,
        interaction: discord.Interaction,
        query: str | None = None,
    ) -> None:
        items = self._applications
        if query:
            q = query.strip().lower()
            items = [
                app
                for app in items
                if q in app["name"].lower()
                or q in app["description"].lower()
                or q in app["category"].lower()
                or any(q in kw.lower() for kw in app.get("keywords", []))
            ]

        embed = discord.Embed(
            title="AIUB Official Applications & Forms" + (f" — `{query}`" if query else ""),
            color=AIUB_BLUE,
        )
        if not items:
            embed.description = (
                f"No exact match for `{query}`. Visit the official AIUB Portal "
                f"({self.bot.settings.aiub_portal_url}) or Noticeboard ({self.bot.settings.aiub_notices_url})."
            )
        else:
            for app in items[:8]:
                val = f"{app['description']}\n**Link:** {app['url']}"
                if app.get("steps"):
                    val += f"\n**How to apply:** {app['steps']}"
                embed.add_field(
                    name=f"{app['name']} ({app['category']})"[:256],
                    value=val[:1024],
                    inline=False,
                )

        apply_aiub_branding(
            embed,
            footer_text="Always submit official applications directly on portal.aiub.edu or aiub.edu.",
            show_thumbnail=True,
        )
        await interaction.response.send_message(embed=embed, ephemeral=False)


async def setup(bot: AIUBCSEBot) -> None:
    await bot.add_cog(NoticesCog(bot))

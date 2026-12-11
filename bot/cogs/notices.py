"""AIUB official noticeboard monitor, server section setup, DM/server notice broadcasting, and AIUB knowledge sync."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.branding import AIUB_BLUE, apply_aiub_branding, truncate_lines
from bot.services.aiub_scraper import detect_exam_metadata
from bot.services.parsers import parse_seat_plan_bytes

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)

BOT_CATEGORY_NAME = "AIUB Student Bot"
NOTICES_CHANNEL_NAME = "aiub-notices"
CHAT_CHANNEL_NAME = "aiub-student-chat"


class NoticesCog(commands.Cog):
    """Monitors AIUB official notices, broadcasts to every server & student inbox, and syncs AIUB knowledge."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot
        self._applications: list[dict[str, Any]] = self._load_applications()
        self._startup_test_ran = False
        self.poll_notices.change_interval(minutes=bot.settings.notice_poll_interval_minutes)

    def _load_applications(self) -> list[dict[str, Any]]:
        path = self.bot.settings.applications_path
        if not path.exists():
            return []
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    async def cog_load(self) -> None:
        self.poll_notices.start()
        self.sync_knowledge_loop.start()

    async def cog_unload(self) -> None:
        self.poll_notices.cancel()
        self.sync_knowledge_loop.cancel()

    # ------------------------------------------------------------------
    # Dedicated "AIUB Student Bot" Section Auto-Setup per Server
    # ------------------------------------------------------------------

    async def ensure_guild_section(self, guild: discord.Guild) -> tuple[discord.TextChannel | None, discord.TextChannel | None]:
        """Ensure the guild has a dedicated 'AIUB Student Bot' category with notices & chat channels."""
        me = guild.me
        if me is None:
            return None, None

        notices_chan: discord.TextChannel | None = None
        chat_chan: discord.TextChannel | None = None

        category = discord.utils.find(
            lambda c: c.name.lower() == BOT_CATEGORY_NAME.lower(),
            guild.categories,
        )

        if me.guild_permissions.manage_channels:
            try:
                if category is None:
                    category = await guild.create_category(
                        BOT_CATEGORY_NAME,
                        reason="AIUB Student Bot dedicated section setup",
                    )

                notices_chan = discord.utils.find(
                    lambda ch: ch.name.lower() == NOTICES_CHANNEL_NAME,
                    category.text_channels,
                )
                if notices_chan is None:
                    notices_chan = await guild.create_text_channel(
                        NOTICES_CHANNEL_NAME,
                        category=category,
                        topic="Automatic official notices from aiub.edu powered by AIUB Student Bot.",
                        reason="AIUB Student Bot dedicated notices channel",
                    )

                chat_chan = discord.utils.find(
                    lambda ch: ch.name.lower() == CHAT_CHANNEL_NAME,
                    category.text_channels,
                )
                if chat_chan is None:
                    chat_chan = await guild.create_text_channel(
                        CHAT_CHANNEL_NAME,
                        category=category,
                        topic="Chat freely with AIUB Student Bot — ask about AIUB, courses, exams, or just hang out!",
                        reason="AIUB Student Bot dedicated chat channel",
                    )
            except discord.HTTPException:
                logger.warning("Could not create AIUB Student Bot section in guild %s", guild.name)

        if notices_chan is not None:
            await self.bot.db.set_notice_subscription(guild.id, notices_chan.id)
        if chat_chan is not None:
            await self.bot.db.set_chat_channel(guild.id, chat_chan.id)

        return notices_chan, chat_chan

    def _resolve_guild_notice_channel(
        self,
        guild: discord.Guild,
        subscribed_map: dict[int, int],
    ) -> discord.TextChannel | None:
        """Find the best writable channel in a guild for posting official AIUB notices."""
        me = guild.me
        if me is None:
            return None

        def _can_send(ch: discord.abc.GuildChannel | None) -> bool:
            if not isinstance(ch, discord.TextChannel):
                return False
            perms = ch.permissions_for(me)
            return perms.send_messages and perms.embed_links

        # 1. Explicit subscription (including auto-created #aiub-notices)
        sub_id = subscribed_map.get(guild.id)
        if sub_id:
            ch = guild.get_channel(sub_id)
            if _can_send(ch):
                return ch  # type: ignore[return-value]

        # 2. Existing channel named aiub-notices / notices / announcements
        for candidate_name in (NOTICES_CHANNEL_NAME, "notices", "aiub-notice", "announcements"):
            ch = discord.utils.find(lambda c: c.name.lower() == candidate_name, guild.text_channels)
            if _can_send(ch):
                return ch

        # 3. Server system channel fallback
        if _can_send(guild.system_channel):
            return guild.system_channel

        return None

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild) -> None:
        """Log guild join cleanly without creating uninvited channels (admins use /setup-aiub-section)."""
        logger.info("Joined guild: %s (ID: %s). Admins can run /setup-aiub-section or /notices-subscribe.", guild.name, guild.id)

    # ------------------------------------------------------------------
    # Background Loops: AIUB Noticeboard Poller & Knowledge Base Sync
    # ------------------------------------------------------------------

    @tasks.loop(hours=12)
    async def sync_knowledge_loop(self) -> None:
        """Periodically crawl official aiub.edu pages to keep the AIUB Knowledge Base fresh."""
        try:
            await self.bot.knowledge.sync_core_pages()
        except Exception:
            logger.exception("Error during scheduled AIUB knowledge sync")

    @sync_knowledge_loop.before_loop
    async def before_sync_knowledge_loop(self) -> None:
        await self.bot.wait_until_ready()

    @tasks.loop(minutes=10)
    async def poll_notices(self) -> None:
        """Periodically check AIUB's official noticeboard, index new notices, and broadcast to servers + inboxes."""
        try:
            already_seeded = await self.bot.db.has_cached_notices()
            fetched_notices = await self.bot.scraper.fetch_notices(limit=20)
            try:
                fetched_news = await self.bot.scraper.fetch_news(limit=15)
            except Exception:
                logger.warning("Failed to poll AIUB News & Events; continuing with notices.")
                fetched_news = []
            fetched = fetched_notices + fetched_news
            new_notices = await self.bot.db.upsert_notices(fetched)
        except Exception as exc:
            logger.exception("Failed to poll AIUB noticeboard / news")
            await self.bot.owner_notifier.notify_problem(
                source="AIUB Notice & News Poller",
                summary="Scheduled poll of aiub.edu notices/news failed.",
                exc=exc,
            )
            return

        if not new_notices:
            return

        # Index notice details + PDF links into AIUB Knowledge Base & notices_cache
        excerpts: dict[str, str] = {}
        pdfs_by_url: dict[str, list[tuple[str, str]]] = {}
        for notice in new_notices[:10]:
            excerpts[notice["url"]] = await self.bot.knowledge.index_notice_page(
                notice["url"],
                notice["title"],
                notice.get("published_date", "Official Notice"),
            )
            try:
                attachments = await self.bot.scraper.find_downloadable_attachments(notice["url"])
                pdf_only = [(lbl, u) for lbl, u in attachments if u.lower().split("?")[0].endswith(".pdf")]
                if pdf_only:
                    pdfs_by_url[notice["url"]] = pdf_only
                    await self.bot.db.update_notice_pdfs(notice["url"], pdf_only)
            except Exception:
                logger.debug("Could not inspect PDF attachments for %s", notice["url"])
            if notice.get("is_seat_plan"):
                await self._try_auto_import_seat_plan(notice)

        # Avoid spamming 20 historical notices on the very first seed run
        if not already_seeded:
            logger.info("Seeded %d initial notices silently into cache and AIUB knowledge base.", len(new_notices))
            return

        await self._broadcast_new_notices(new_notices[:5], excerpts, pdfs_by_url)

    @poll_notices.before_loop
    async def before_poll_notices(self) -> None:
        await self.bot.wait_until_ready()
        if os.getenv("TEST_BROADCAST_ON_START") == "1" and not self._startup_test_ran:
            self._startup_test_ran = True
            await self.run_latest_notice_broadcast()

    async def run_latest_notice_broadcast(self) -> tuple[int, int, str]:
        """Ensure every server has its own AIUB Student Bot section and broadcast the latest AIUB notice everywhere."""
        # Make sure the creator/owner is also enrolled in DM inbox notices
        owner = await self.bot.owner_notifier.resolve_owner()
        if owner is not None:
            await self.bot.db.ensure_dm_notice_subscriber(owner.id)

        # Ensure every joined server has the dedicated 'AIUB Student Bot' section
        for guild in list(self.bot.guilds):
            await self.ensure_guild_section(guild)

        fetched = await self.bot.scraper.fetch_notices(limit=10)
        if not fetched:
            return 0, 0, "No notices found"
        await self.bot.db.upsert_notices(fetched)

        latest = fetched[0]
        excerpt = await self.bot.knowledge.index_notice_page(
            latest["url"],
            latest["title"],
            latest.get("published_date", "Official Notice"),
        )
        pdfs_by_url: dict[str, list[tuple[str, str]]] = {}
        try:
            attachments = await self.bot.scraper.find_downloadable_attachments(latest["url"])
            pdf_only = [(lbl, u) for lbl, u in attachments if u.lower().split("?")[0].endswith(".pdf")]
            if pdf_only:
                pdfs_by_url[latest["url"]] = pdf_only
                await self.bot.db.update_notice_pdfs(latest["url"], pdf_only)
        except Exception:
            logger.debug("Could not inspect PDF attachments for %s", latest["url"])

        servers_sent, dms_sent = await self._broadcast_new_notices(
            [latest],
            {latest["url"]: excerpt},
            pdfs_by_url,
        )
        logger.info(
            "Latest notice broadcast complete: '%s' -> %d server(s), %d DM inbox(es), %d PDF(s).",
            latest["title"],
            servers_sent,
            dms_sent,
            len(pdfs_by_url.get(latest["url"], [])),
        )
        return servers_sent, dms_sent, latest["title"]

    async def _broadcast_new_notices(
        self,
        notices: list[dict[str, Any]],
        excerpts: dict[str, str],
        pdfs_by_url: dict[str, list[tuple[str, str]]] | None = None,
    ) -> tuple[int, int]:
        """Broadcast new AIUB notices (with PDF links when present) to EVERY server section & connected student inbox."""
        pdfs_map = pdfs_by_url or {}
        embeds: list[discord.Embed] = []
        for notice in notices:
            desc = excerpts.get(notice["url"], "")
            embed = discord.Embed(
                title=notice["title"][:256],
                url=notice["url"],
                description=(desc[:320] + "…") if len(desc) > 320 else (desc or None),
                color=discord.Color.gold() if notice.get("is_seat_plan") else AIUB_BLUE,
            )
            embed.add_field(name="Category", value=notice.get("category", "AIUB Notice"), inline=True)
            embed.add_field(name="Date", value=notice.get("published_date", "Official Notice"), inline=True)

            notice_pdfs = pdfs_map.get(notice["url"], [])
            if notice_pdfs:
                pdf_lines = [f"📄 [{lbl}]({u})" for lbl, u in notice_pdfs[:6]]
                embed.add_field(
                    name=f"Attached PDF{'s' if len(notice_pdfs) > 1 else ''}",
                    value=truncate_lines(pdf_lines, max_chars=1024),
                    inline=False,
                )

            apply_aiub_branding(
                embed,
                footer_text="Official AIUB Noticeboard • Use /dm-notices to manage inbox alerts",
                show_thumbnail=True,
            )
            embeds.append(embed)

        # 1. Broadcast to every subscribed server's dedicated #aiub-notices channel
        servers_sent = 0
        subscribed_map = dict(await self.bot.db.get_notice_subscriptions())
        for guild in list(self.bot.guilds):
            channel = self._resolve_guild_notice_channel(guild, subscribed_map)
            if channel is None:
                continue
            sent_here = False
            for embed in embeds:
                try:
                    await channel.send(embed=embed)
                    sent_here = True
                except discord.HTTPException:
                    logger.warning("Could not post notice to guild %s channel %s", guild.name, channel.id)
            if sent_here:
                servers_sent += 1

        # 2. Broadcast to every subscribed/active student inbox (DM)
        dms_sent = 0
        dm_user_ids = await self.bot.db.get_dm_notice_subscribers()
        for uid in dm_user_ids:
            user = self.bot.get_user(uid)
            if user is None:
                try:
                    user = await self.bot.fetch_user(uid)
                except discord.HTTPException:
                    continue
            sent_dm = False
            for embed in embeds:
                try:
                    await user.send(embed=embed)
                    sent_dm = True
                    await asyncio.sleep(0.35)
                except discord.Forbidden:
                    break
                except discord.HTTPException:
                    break
            if sent_dm:
                dms_sent += 1

        return servers_sent, dms_sent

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

    # ------------------------------------------------------------------
    # Slash Commands
    # ------------------------------------------------------------------

    @app_commands.command(name="news", description="View the latest official news & events from AIUB.")
    @app_commands.describe(count="Number of recent AIUB news articles to show (1-10).")
    async def news(
        self,
        interaction: discord.Interaction,
        count: app_commands.Range[int, 1, 10] = 6,
    ) -> None:
        await interaction.response.defer(thinking=True)
        try:
            items = await self.bot.scraper.fetch_news(limit=count)
            if items:
                await self.bot.db.upsert_notices(items)
        except Exception:
            logger.exception("Live AIUB news fetch failed")
            items = []

        if not items:
            await interaction.followup.send(
                "Could not fetch live AIUB News & Events right now. Visit https://www.aiub.edu/category/news-events directly.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="Latest Official AIUB News & Events",
            url="https://www.aiub.edu/category/news-events",
            color=AIUB_BLUE,
        )
        for item in items[:count]:
            embed.add_field(
                name=f"[{item.get('published_date', 'AIUB News')}] {item['title']}"[:256],
                value=f"[Read full article on aiub.edu]({item['url']})",
                inline=False,
            )
        apply_aiub_branding(embed, footer_text="Source: aiub.edu/category/news-events • Auto-monitored every 10 min", show_thumbnail=True)
        await interaction.followup.send(embed=embed)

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
        # Ensure PDF links are populated for the displayed notices
        for item in items[:5]:
            if not item.get("pdfs"):
                try:
                    attachments = await self.bot.scraper.find_downloadable_attachments(item["url"])
                    pdf_only = [(lbl, u) for lbl, u in attachments if u.lower().split("?")[0].endswith(".pdf")]
                    if pdf_only:
                        await self.bot.db.update_notice_pdfs(item["url"], pdf_only)
                        item["pdfs"] = [{"label": lbl, "url": u} for lbl, u in pdf_only]
                except Exception:
                    pass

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
                pdf_suffix = ""
                if item.get("pdfs"):
                    pdf_links = " | ".join(f"[PDF]({p['url']})" for p in item["pdfs"][:3])
                    pdf_suffix = f" — 📄 {pdf_links}"
                lines.append(f"• {tag}[{item['title']}]({item['url']}) — *{date_str}*{pdf_suffix}")
            embed.description = truncate_lines(lines, max_chars=3900)

        apply_aiub_branding(
            embed,
            footer_text=f"Source: {self.bot.settings.aiub_notices_url}",
            show_thumbnail=True,
        )
        await interaction.followup.send(embed=embed)

    @app_commands.command(
        name="dm-notices",
        description="Turn automatic AIUB official notice alerts in your DM inbox ON or OFF.",
    )
    @app_commands.describe(enabled="True to receive new AIUB notices in your DM inbox, False to mute them.")
    async def dm_notices(self, interaction: discord.Interaction, enabled: bool = True) -> None:
        await self.bot.db.set_dm_notice_subscription(interaction.user.id, enabled)
        if enabled:
            await interaction.response.send_message(
                "You're subscribed! Whenever AIUB posts a new official notice on `aiub.edu`, I'll send it straight to your DM inbox.",
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                "Muted DM notice alerts for your inbox. You can re-enable them anytime with `/dm-notices enabled:True`.",
                ephemeral=True,
            )

    @app_commands.command(
        name="setup-aiub-section",
        description="[Admin] Create the dedicated 'AIUB Student Bot' section (#aiub-notices & #aiub-student-chat).",
    )
    @app_commands.default_permissions(manage_guild=True)
    async def setup_aiub_section(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        notices_chan, chat_chan = await self.ensure_guild_section(interaction.guild)
        if notices_chan is None:
            await interaction.followup.send(
                "I need the **Manage Channels** permission to create the dedicated `AIUB Student Bot` section automatically. "
                "Alternatively, use `/notices-subscribe` and `/chat-channel` to point me to existing channels!",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"Dedicated **{BOT_CATEGORY_NAME}** section is ready!\n"
            f"• Official AIUB notices → {notices_chan.mention}\n"
            + (f"• Open AIUB Student Bot chat → {chat_chan.mention}" if chat_chan else ""),
            ephemeral=True,
        )

    @app_commands.command(
        name="notices-subscribe",
        description="[Admin] Set a specific channel to receive automatic official AIUB notice updates.",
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
        name="aiub-sync",
        description="[Creator Only] Crawl and refresh the bot's AIUB official website & notice knowledge base.",
    )
    @app_commands.default_permissions(administrator=True)
    async def aiub_sync(self, interaction: discord.Interaction) -> None:
        owner = await self.bot.owner_notifier.resolve_owner()
        if owner is None or interaction.user.id != owner.id:
            await interaction.response.send_message(
                "Only the bot creator can run `/aiub-sync`.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        pages_synced = await self.bot.knowledge.sync_core_pages()
        fetched = await self.bot.scraper.fetch_notices(limit=20)
        await self.bot.db.upsert_notices(fetched)
        for notice in fetched[:8]:
            await self.bot.knowledge.index_notice_page(
                notice["url"],
                notice["title"],
                notice.get("published_date", "Official Notice"),
            )
        total_pages, latest = await self.bot.db.get_knowledge_stats()
        await interaction.followup.send(
            f"Synced **{pages_synced}** core `aiub.edu` pages and indexed latest notices.\n"
            f"Total AIUB Knowledge Base entries: **{total_pages}** (last updated: `{latest or 'now'}`).",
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


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(NoticesCog(bot))

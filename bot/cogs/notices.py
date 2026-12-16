"""AIUB official noticeboard monitor, server section setup, DM/server notice broadcasting, and AIUB knowledge sync."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import re
from typing import TYPE_CHECKING, Any

import aiohttp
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
_DISCORD_MAX_UPLOAD_BYTES = 8 * 1024 * 1024  # 8 MB safe limit for standard Discord DM uploads


def _notice_url_hash(url: str) -> str:
    return hashlib.sha256((url or "").strip().encode("utf-8")).hexdigest()[:16]


def build_notice_card(
    notice: dict[str, Any],
    excerpt: str = "",
    notice_pdfs: list[tuple[str, str]] | None = None,
) -> discord.Embed:
    """Build the clean, structured AIUB Notice card with clickable PDF links and official verification note."""
    pdfs = notice_pdfs or []
    pub_date = notice.get("published_date") or "Official Notice"
    notice_url = notice.get("url") or "https://www.aiub.edu/category/notices"

    parts: list[str] = [f"Published Date: {pub_date}"]
    if pdfs:
        parts.append("─" * 32)
        parts.extend(f"[{lbl}]({u})" for lbl, u in pdfs[:10])
    elif excerpt:
        parts.append("─" * 32)
        parts.append((excerpt[:360] + "…") if len(excerpt) > 360 else excerpt)

    parts.append("─" * 32)
    parts.append(
        f"Note from AIUB Student Bot: Always verify information from official [aiub.edu]({notice_url}) sources.\n"
        "Remember, this bot is not a replacement for official announcements.\n"
        "If you face any issues, or a notice is not correct, report it using `/report-bug`."
    )

    embed = discord.Embed(
        title=notice["title"][:256],
        url=notice_url,
        description="\n\n".join(parts)[:4096],
        color=discord.Color.gold() if notice.get("is_seat_plan") else AIUB_BLUE,
    )
    apply_aiub_branding(
        embed,
        footer_text=f"{notice.get('category', 'AIUB Notice')} • Use /dm-notices to manage inbox alerts",
        show_thumbnail=True,
    )
    return embed


def build_notice_view(
    notice_url: str,
    notice_pdfs: list[tuple[str, str]] | None = None,
) -> discord.ui.View:
    """Build interactive Details link button + persistent 'Select a PDF to send to your DM' dropdown."""
    view = discord.ui.View(timeout=None)
    view.add_item(
        discord.ui.Button(
            label="Details",
            style=discord.ButtonStyle.link,
            url=notice_url,
            row=0,
        )
    )
    pdfs = notice_pdfs or []
    if pdfs:
        options = [
            discord.SelectOption(
                label=f"PDF {idx + 1}",
                description=((lbl[:97] + "...") if len(lbl) > 100 else lbl) or f"Download PDF {idx + 1}",
                value=str(idx),
            )
            for idx, (lbl, _) in enumerate(pdfs[:25])
        ]
        view.add_item(
            discord.ui.Select(
                placeholder="Select a PDF to send to your DM",
                custom_id=f"notice_pdf:{_notice_url_hash(notice_url)}",
                min_values=1,
                max_values=1,
                options=options,
                row=1,
            )
        )
    return view


def _extract_details_url_from_message(message: discord.Message | None) -> str | None:
    """Extract the official notice URL from the message's Details link button or embed URL."""
    if message is None:
        return None
    for row in getattr(message, "components", []) or []:
        for child in getattr(row, "children", []) or []:
            url = getattr(child, "url", None)
            if url:
                return str(url)
    for emb in getattr(message, "embeds", []) or []:
        if emb.url:
            return str(emb.url)
    return None


class NoticesCog(commands.Cog):
    """Monitors AIUB official notices, broadcasts to every server & student inbox, and syncs AIUB knowledge."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot
        self._applications: list[dict[str, Any]] = self._load_applications()
        self._startup_test_ran = False
        self._poll_cycle = 0
        self._consecutive_poll_failures = 0
        self._base_poll_seconds = max(30, int(os.getenv("NOTICE_POLL_INTERVAL_SECONDS", "60") or "60"))
        self.poll_notices.change_interval(seconds=self._base_poll_seconds)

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
                verified_role = discord.utils.find(
                    lambda r: r.name.lower() == "verified aiub student",
                    guild.roles,
                )
                base_overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
                    guild.default_role: discord.PermissionOverwrite(
                        view_channel=False,
                        send_messages=False,
                        read_message_history=False,
                    ),
                    me: discord.PermissionOverwrite(
                        view_channel=True,
                        send_messages=True,
                        embed_links=True,
                        read_message_history=True,
                    ),
                }
                if verified_role is not None:
                    base_overwrites[verified_role] = discord.PermissionOverwrite(
                        view_channel=True,
                        send_messages=True,
                        read_message_history=True,
                    )

                if category is None:
                    category = await guild.create_category(
                        BOT_CATEGORY_NAME,
                        overwrites=base_overwrites,
                        reason="AIUB Student Bot dedicated section setup",
                    )

                notices_chan = discord.utils.find(
                    lambda ch: ch.name.lower() == NOTICES_CHANNEL_NAME,
                    category.text_channels,
                )
                if notices_chan is None:
                    notices_ow = dict(base_overwrites)
                    if verified_role is not None:
                        notices_ow[verified_role] = discord.PermissionOverwrite(
                            view_channel=True,
                            send_messages=False,
                            read_message_history=True,
                        )
                    notices_chan = await guild.create_text_channel(
                        NOTICES_CHANNEL_NAME,
                        category=category,
                        overwrites=notices_ow,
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
                        overwrites=base_overwrites,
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
        """Automatically set up #aiub-notices and subscribe newly joined servers for instant AIUB notices."""
        await self.ensure_guild_section(guild)
        logger.info("Joined guild: %s (ID: %s) and ensured #aiub-notices subscription.", guild.name, guild.id)

    async def _collect_posted_notice_urls(self) -> set[str]:
        """Collect notice URLs already posted in connected #aiub-notices channels (survives cloud restarts)."""
        posted: set[str] = set()
        subscribed_map = dict(await self.bot.db.get_notice_subscriptions())
        for guild in list(self.bot.guilds):
            ch = self._resolve_guild_notice_channel(guild, subscribed_map)
            if ch is None:
                continue
            try:
                async for msg in ch.history(limit=20):
                    url = _extract_details_url_from_message(msg)
                    if url:
                        posted.add(url.strip())
            except discord.HTTPException:
                continue
        return posted

    async def _collect_dm_recipient_ids(self) -> list[int]:
        """Gather every DM subscriber + every human member across all connected servers + creator, minus explicit opt-outs."""
        opt_outs = await self.bot.db.get_dm_notice_opt_outs()
        recipients: set[int] = set(await self.bot.db.get_dm_notice_subscribers())

        try:
            owner = await self.bot.owner_notifier.resolve_owner()
            if owner is not None:
                recipients.add(owner.id)
        except Exception:
            pass

        for guild in list(self.bot.guilds):
            if guild.owner_id:
                recipients.add(guild.owner_id)
            for member in guild.members:
                if not member.bot:
                    recipients.add(member.id)

        return sorted(recipients - opt_outs)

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

    @tasks.loop(seconds=30)
    async def poll_notices(self) -> None:
        """Check aiub.edu every 30s, index new notices immediately, and broadcast to every server & user inbox."""
        self._poll_cycle += 1
        try:
            already_seeded = await self.bot.db.has_cached_notices()
            fetched_notices = await self.bot.scraper.fetch_notices(limit=20)
            fetched_news: list[dict[str, Any]] = []
            # Poll news every 2nd cycle (60s) so slow news pages never delay official notices
            if self._poll_cycle % 2 == 1:
                try:
                    fetched_news = await self.bot.scraper.fetch_news(limit=15)
                except Exception:
                    logger.warning("Failed to poll AIUB News & Events; continuing with notices.")
            fetched = fetched_notices + fetched_news
            new_notices = await self.bot.db.upsert_notices(fetched)
            if self._consecutive_poll_failures > 0:
                prev_failures = self._consecutive_poll_failures
                self._consecutive_poll_failures = 0
                self.poll_notices.change_interval(seconds=self._base_poll_seconds)
                logger.info("aiub.edu noticeboard recovered; resumed %ds polling.", self._base_poll_seconds)
                await self.bot.owner_notifier.notify_resolved(
                    source="AIUB Notice & News Poller",
                    summary=(
                        f"aiub.edu noticeboard is back online after {prev_failures} failed check(s). "
                        f"Normal {self._base_poll_seconds}s real-time polling has resumed."
                    ),
                )
        except (TimeoutError, aiohttp.ClientError) as exc:
            self._consecutive_poll_failures += 1
            # Back off gracefully during aiub.edu maintenance (60s -> 120s -> ... -> 300s)
            backoff_seconds = min(300, self._base_poll_seconds * min(5, self._consecutive_poll_failures))
            self.poll_notices.change_interval(seconds=backoff_seconds)
            logger.warning(
                "Upstream aiub.edu outage/timeout (%d consecutive, next check in %ds): %s",
                self._consecutive_poll_failures,
                backoff_seconds,
                exc,
            )
            # Send ONE clean informational notice (no traceback) if aiub.edu stays down for ~2 hours
            if self._consecutive_poll_failures == 25:
                await self.bot.owner_notifier.notify_problem(
                    source="AIUB Notice & News Poller",
                    summary=(
                        f"Upstream notice: aiub.edu has been returning errors/timeouts ({type(exc).__name__}) for ~2 hours. "
                        "Cached notices are being served automatically and polling will resume as soon as aiub.edu recovers."
                    ),
                    exc=None,
                )
            return
        except Exception as exc:
            logger.exception("Unexpected error in AIUB Notice & News Poller")
            await self.bot.owner_notifier.notify_problem(
                source="AIUB Notice & News Poller",
                summary="Unexpected error while polling aiub.edu notices/news.",
                exc=exc,
            )
            return

        if not new_notices:
            return

        # On a fresh cloud container boot (ephemeral SQLite), compare against #aiub-notices history:
        # if a brand-new notice dropped on aiub.edu that hasn't been posted yet, deliver it immediately
        # without re-posting historical notices that are already in #aiub-notices!
        to_broadcast: list[dict[str, Any]]
        if not already_seeded:
            posted_urls = await self._collect_posted_notice_urls()
            if posted_urls:
                # Only broadcast notices newer than the first already-posted notice in the feed
                fresh_missed: list[dict[str, Any]] = []
                for n in fetched_notices[:5]:
                    if n["url"].strip() in posted_urls:
                        break
                    fresh_missed.append(n)
                to_broadcast = fresh_missed[:3] if fresh_missed else []
                if not to_broadcast:
                    logger.info(
                        "Seeded %d notices silently on boot (latest notice already posted in #aiub-notices).",
                        len(new_notices),
                    )
                    return
            else:
                logger.info("Seeded %d initial notices silently into cache and AIUB knowledge base.", len(new_notices))
                return
        else:
            to_broadcast = new_notices[:5]

        # Index notice details + PDF links into AIUB Knowledge Base & notices_cache
        excerpts: dict[str, str] = {}
        pdfs_by_url: dict[str, list[tuple[str, str]]] = {}
        for notice in to_broadcast:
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

        # Send oldest-new -> newest-new so the most recent notice lands at the bottom
        servers_sent, dms_sent = await self._broadcast_new_notices(
            list(reversed(to_broadcast)),
            excerpts,
            pdfs_by_url,
        )
        logger.info(
            "Instant AIUB notice broadcast: %d new notice(s) -> %d server(s), %d DM inbox(es).",
            len(to_broadcast),
            servers_sent,
            dms_sent,
        )

    @poll_notices.before_loop
    async def before_poll_notices(self) -> None:
        await self.bot.wait_until_ready()
        # Ensure every connected server has #aiub-notices subscribed on boot
        for guild in list(self.bot.guilds):
            try:
                await self.ensure_guild_section(guild)
            except Exception:
                pass
        # Always ensure the creator is enrolled in automatic DM inbox notices on every cloud boot
        try:
            owner = await self.bot.owner_notifier.resolve_owner()
            if owner is not None:
                await self.bot.db.ensure_dm_notice_subscriber(owner.id)
        except Exception:
            pass
        if os.getenv("TEST_BROADCAST_ON_START") == "1" and not self._startup_test_ran:
            self._startup_test_ran = True
            await self.run_latest_notice_broadcast()

    @poll_notices.error
    async def on_poll_notices_error(self, error: BaseException) -> None:
        logger.exception("Unhandled error in 30s AIUB notice poller (continuing loop): %s", error)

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

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        """Handle persistent 'Select a PDF to send to your DM' dropdowns on notice cards."""
        if interaction.type != discord.InteractionType.component:
            return
        data = interaction.data or {}
        cid = str(data.get("custom_id") or "")
        if not cid.startswith("notice_pdf:"):
            return

        values = data.get("values") or []
        if not values or not str(values[0]).isdigit():
            return
        pdf_idx = int(values[0])

        await interaction.response.defer(ephemeral=True, thinking=True)

        notice_url = _extract_details_url_from_message(interaction.message)
        if not notice_url:
            await interaction.followup.send(
                "Could not locate the source URL for this notice. Please open the notice directly via the Details button.",
                ephemeral=True,
            )
            return

        # 1. Try cached PDF links from SQLite first; 2. Fall back to live extraction from aiub.edu (survives cloud restarts!)
        pdfs: list[tuple[str, str]] = []
        try:
            recent = await self.bot.db.get_recent_notices(limit=40)
            for row in recent:
                if row.get("url") == notice_url and row.get("pdf_urls"):
                    pdfs = [(str(lbl), str(u)) for lbl, u in row["pdf_urls"]]
                    break
        except Exception:
            pass

        if not pdfs:
            try:
                attachments = await self.bot.scraper.find_downloadable_attachments(notice_url)
                pdfs = [(lbl, u) for lbl, u in attachments if u.lower().split("?")[0].endswith(".pdf")]
                if pdfs:
                    await self.bot.db.update_notice_pdfs(notice_url, pdfs)
            except Exception:
                logger.warning("Could not fetch live PDF links for %s", notice_url)

        if pdf_idx < 0 or pdf_idx >= len(pdfs):
            await interaction.followup.send(
                f"Selected PDF is no longer available on this notice. View the notice directly: {notice_url}",
                ephemeral=True,
            )
            return

        pdf_label, pdf_url = pdfs[pdf_idx]
        notice_title = (
            interaction.message.embeds[0].title
            if (interaction.message and interaction.message.embeds and interaction.message.embeds[0].title)
            else "AIUB Official Notice"
        )

        # Download actual PDF bytes and send directly to the student's Discord DM inbox
        safe_filename = re.sub(r"[^A-Za-z0-9._-]+", "_", pdf_label).strip("_")[:80] or f"aiub_notice_pdf_{pdf_idx + 1}"
        if not safe_filename.lower().endswith(".pdf"):
            safe_filename += ".pdf"

        pdf_bytes: bytes | None = None
        try:
            pdf_bytes = await self.bot.scraper.download_bytes(pdf_url, max_bytes=15 * 1024 * 1024)
        except Exception:
            logger.warning("Could not download PDF bytes for %s; falling back to direct link in DM.", pdf_url)

        dm_embed = discord.Embed(
            title=f"PDF {pdf_idx + 1}: {pdf_label}"[:256],
            url=pdf_url,
            description=(
                f"**Notice:** [{notice_title}]({notice_url})\n"
                f"**Direct PDF Link:** [{pdf_label}]({pdf_url})"
            ),
            color=AIUB_BLUE,
        )
        apply_aiub_branding(dm_embed, footer_text="Official AIUB Notice PDF • Delivered to your DM")

        try:
            if pdf_bytes is not None and len(pdf_bytes) <= _DISCORD_MAX_UPLOAD_BYTES:
                discord_file = discord.File(io.BytesIO(pdf_bytes), filename=safe_filename)
                await interaction.user.send(embed=dm_embed, file=discord_file)
            else:
                await interaction.user.send(embed=dm_embed)
            await interaction.followup.send(
                f"Sent **PDF {pdf_idx + 1} ({pdf_label})** directly to your Discord DM inbox.",
                ephemeral=True,
            )
        except discord.Forbidden:
            await interaction.followup.send(
                f"I could not send a DM because your server DMs are disabled.\nDirect link for **PDF {pdf_idx + 1} ({pdf_label})**: {pdf_url}",
                ephemeral=True,
            )
        except discord.HTTPException:
            await interaction.followup.send(
                f"Could not attach the PDF in DM right now. Direct link for **{pdf_label}**: {pdf_url}",
                ephemeral=True,
            )

    async def _broadcast_new_notices(
        self,
        notices: list[dict[str, Any]],
        excerpts: dict[str, str],
        pdfs_by_url: dict[str, list[tuple[str, str]]] | None = None,
    ) -> tuple[int, int]:
        """Broadcast new AIUB notices (with Details button & Send-PDF-to-DM dropdown) to every server & DM inbox."""
        pdfs_map = pdfs_by_url or {}
        cards: list[tuple[discord.Embed, discord.ui.View]] = []
        for notice in notices:
            notice_pdfs = pdfs_map.get(notice["url"], [])
            embed = build_notice_card(notice, excerpt=excerpts.get(notice["url"], ""), notice_pdfs=notice_pdfs)
            view = build_notice_view(notice["url"], notice_pdfs=notice_pdfs)
            cards.append((embed, view))

        # 1. Broadcast to every subscribed server's dedicated #aiub-notices channel
        servers_sent = 0
        subscribed_map = dict(await self.bot.db.get_notice_subscriptions())
        for guild in list(self.bot.guilds):
            channel = self._resolve_guild_notice_channel(guild, subscribed_map)
            if channel is None:
                continue
            sent_here = False
            for embed, view in cards:
                try:
                    await channel.send(embed=embed, view=view)
                    sent_here = True
                except discord.HTTPException:
                    logger.warning("Could not post notice to guild %s channel %s", guild.name, channel.id)
            if sent_here:
                servers_sent += 1

        # 2. Broadcast to every subscribed/verified student inbox (DM) — survives cloud restarts!
        dms_sent = 0
        dm_user_ids = await self._collect_dm_recipient_ids()
        for uid in dm_user_ids:
            user = self.bot.get_user(uid)
            if user is None:
                try:
                    user = await self.bot.fetch_user(uid)
                except discord.HTTPException:
                    continue
            sent_dm = False
            for embed, view in cards:
                try:
                    await user.send(embed=embed, view=view)
                    sent_dm = True
                    await asyncio.sleep(0.25)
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
        from_cache = False
        try:
            items = await self.bot.scraper.fetch_news(limit=count)
            if items:
                await self.bot.db.upsert_notices(items)
        except Exception:
            logger.warning("Live AIUB news fetch failed; falling back to cached news")
            cached = await self.bot.db.get_recent_notices(limit=30)
            items = [n for n in cached if (n.get("category") or "").lower().startswith("aiub news")][:count]
            from_cache = bool(items)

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
        news_footer = (
            "Source: aiub.edu/category/news-events • Cached (aiub.edu temporarily unavailable)"
            if from_cache
            else "Source: aiub.edu/category/news-events • Auto-monitored 24/7"
        )
        apply_aiub_branding(embed, footer_text=news_footer, show_thumbnail=True)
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

        live_fetch_ok = True
        if refresh:
            try:
                fetched = await self.bot.scraper.fetch_notices(limit=25)
                await self.bot.db.upsert_notices(fetched)
                if self.bot.owner_notifier.has_active_incident("/notices live refresh"):
                    await self.bot.owner_notifier.notify_resolved(
                        source="/notices live refresh",
                        summary="/notices live refresh from aiub.edu is working normally again.",
                    )
            except (TimeoutError, aiohttp.ClientError) as exc:
                live_fetch_ok = False
                logger.warning("Live AIUB notice fetch failed (%s); falling back to cached notices.", type(exc).__name__)
            except Exception as exc:
                live_fetch_ok = False
                logger.exception("Unexpected error during /notices live refresh; falling back to cached notices")
                await self.bot.owner_notifier.notify_problem(
                    source="/notices live refresh",
                    summary="Unexpected error during /notices refresh (served cached notices).",
                    user=interaction.user,
                    guild_name=interaction.guild.name if interaction.guild else None,
                    exc=exc,
                )

        items = await self.bot.db.get_recent_notices(limit=8, keyword=keyword)
        # Ensure PDF links are populated for the displayed notices only when aiub.edu is reachable
        if live_fetch_ok:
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

        notices_footer = (
            f"Source: {self.bot.settings.aiub_notices_url} • Cached (aiub.edu temporarily unavailable)"
            if not live_fetch_ok
            else f"Source: {self.bot.settings.aiub_notices_url}"
        )
        apply_aiub_branding(
            embed,
            footer_text=notices_footer,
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

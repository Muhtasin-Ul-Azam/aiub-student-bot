"""Official AIUB website knowledge harvester and retrieval service."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

import aiohttp
from bs4 import BeautifulSoup

if TYPE_CHECKING:
    from bot.services.database import Database

logger = logging.getLogger(__name__)

_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")

# Core official public pages on aiub.edu covering campus, academics, rules, faculties, offices & admissions
AIUB_SEED_PAGES: tuple[tuple[str, str], ...] = (
    ("https://www.aiub.edu/about/Information", "About AIUB"),
    ("https://www.aiub.edu/about/Rules-Of-Entry", "Campus Entry Rules"),
    ("https://www.aiub.edu/academic-calendar", "Academic Calendar"),
    ("https://www.aiub.edu/academic-regulations", "Academic Regulations & Grading"),
    ("https://www.aiub.edu/admission", "Admissions & Programs"),
    ("https://www.aiub.edu/faculties/fst", "Faculty of Science & Technology (FST)"),
    ("https://www.aiub.edu/faculties/engg", "Faculty of Engineering (FE)"),
    ("https://www.aiub.edu/faculties/fba", "Faculty of Business Administration (FBA)"),
    ("https://www.aiub.edu/faculties/fass", "Faculty of Arts & Social Sciences (FASS)"),
    ("https://www.aiub.edu/faculties/fhls", "Faculty of Health & Life Sciences (FHLS)"),
    ("https://www.aiub.edu/offices/oce", "Office of Controller of Examinations"),
    ("https://www.aiub.edu/contact-us", "Campus Contact & Location"),
)

_NOTICE_HINTS = (
    "notice",
    "notices",
    "announcement",
    "convocation",
    "holiday",
    "exam",
    "midterm",
    "final",
    "registration",
    "semester",
    "scholarship",
    "internship",
    "latest",
    "aiub",
)


def extract_clean_page_text(html: str, max_chars: int = 8000) -> tuple[str, str]:
    """Return (page_title, clean_main_text) from an official aiub.edu HTML document."""
    soup = BeautifulSoup(html, "html.parser")
    title = ""
    if soup.title and soup.title.string:
        title = " ".join(_INVISIBLE_RE.sub("", soup.title.string).split())

    container = soup.select_one("main") or soup.body or soup
    # Strip boilerplate / non-content tags
    for tag in container.select("script, style, noscript, nav, footer, header, iframe, svg"):
        tag.decompose()

    raw_text = container.get_text(" ", strip=True)
    clean_text = " ".join(_INVISIBLE_RE.sub("", raw_text).split())
    return title[:200], clean_text[:max_chars]


class AIUBKnowledgeService:
    """Crawls public aiub.edu pages and notices into SQLite for grounded AIUB answers."""

    def __init__(self, db: Database, timeout_seconds: int = 20) -> None:
        self.db = db
        self.timeout = aiohttp.ClientTimeout(total=timeout_seconds)

    async def sync_core_pages(self) -> int:
        """Fetch and store all core official AIUB website pages."""
        headers = {"User-Agent": "AIUB-Student-Discord-Bot/1.0 (+https://www.aiub.edu)"}
        synced = 0
        async with aiohttp.ClientSession(timeout=self.timeout, headers=headers) as session:
            for url, section in AIUB_SEED_PAGES:
                try:
                    async with session.get(url) as resp:
                        if resp.status != 200:
                            logger.warning("Skipping %s (HTTP %s)", url, resp.status)
                            continue
                        html = await resp.text()
                    title, content = extract_clean_page_text(html)
                    if len(content) < 60:
                        continue
                    await self.db.upsert_knowledge_page(
                        url=url,
                        title=title or section,
                        section=section,
                        content=content,
                    )
                    synced += 1
                except Exception:
                    logger.warning("Failed to crawl AIUB page %s", url)
        logger.info("AIUB Knowledge Base synced %d/%d core pages.", synced, len(AIUB_SEED_PAGES))
        return synced

    async def index_notice_page(self, url: str, title: str, published_date: str) -> str:
        """Fetch an individual AIUB notice page, store it in aiub_knowledge, and return a short excerpt."""
        headers = {"User-Agent": "AIUB-Student-Discord-Bot/1.0 (+https://www.aiub.edu)"}
        excerpt = ""
        try:
            async with aiohttp.ClientSession(timeout=self.timeout, headers=headers) as session:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        ctype = (resp.headers.get("content-type") or "").lower()
                        if "text/html" in ctype:
                            html = await resp.text()
                            _, content = extract_clean_page_text(html, max_chars=5000)
                            if content:
                                await self.db.upsert_knowledge_page(
                                    url=url,
                                    title=f"AIUB Notice ({published_date}): {title}"[:240],
                                    section="Official AIUB Notice",
                                    content=content,
                                )
                                excerpt = content[:350]
        except Exception:
            logger.debug("Could not fetch notice detail body for %s", url)
        return excerpt

    async def build_context_for_query(self, query: str, max_chars: int = 2400) -> str:
        """Return grounded official AIUB website & notice excerpts relevant to a student's question."""
        if not query or len(query.strip()) < 3:
            return ""

        matches = await self.db.search_knowledge(query, limit=3)
        parts: list[str] = []

        for item in matches:
            snippet = item["content"][:650]
            parts.append(f"[{item['section']} — {item['title']}] ({item['url']})\n{snippet}")

        # If the student asks about notices/recent AIUB updates, include the latest cached headlines
        q_lower = query.lower()
        if any(hint in q_lower for hint in _NOTICE_HINTS):
            recent = await self.db.get_recent_notices(limit=5)
            if recent:
                lines = [f"- {n['published_date']}: {n['title']} ({n['url']})" for n in recent]
                parts.append("[Latest Official AIUB Notices]\n" + "\n".join(lines))

        if not parts:
            return ""

        combined = "\n\n".join(parts)
        return combined[:max_chars]

"""Official AIUB website knowledge harvester and grounded RAG retrieval service.

Crawls all 5 AIUB faculties (FST, FE, FBA, FASS, FHLS), every undergraduate & graduate
degree curriculum, faculty directories, admission policies, scholarships, academic
regulations, and live official notices into SQLite for accurate cross-department answers.
"""

from __future__ import annotations

import asyncio
import logging
import re
import socket
from typing import TYPE_CHECKING

import aiohttp
from bs4 import BeautifulSoup

if TYPE_CHECKING:
    from bot.services.database import Database

logger = logging.getLogger(__name__)

_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_WORD_RE = re.compile(r"[a-zA-Z0-9\u0980-\u09FF]{2,}")
_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# Comprehensive official public pages on aiub.edu (49 pages across all 5 faculties, curricula, admissions & faculty lists)
AIUB_SEED_PAGES: tuple[tuple[str, str], ...] = (
    # University Overview, Rules, Calendar, Exams & Admissions
    ("https://www.aiub.edu/about/Information", "About AIUB"),
    ("https://www.aiub.edu/about/Rules-Of-Entry", "Campus Entry Rules"),
    ("https://www.aiub.edu/academic-calendar", "Academic Calendar"),
    ("https://www.aiub.edu/academic-regulations", "Academic Regulations & Grading"),
    ("https://www.aiub.edu/admission", "Admissions & Programs Overview"),
    ("https://www.aiub.edu/admission/apply-now-for-admission", "Admission Application Process"),
    ("https://www.aiub.edu/admission/admission-policy", "Admission Policy & Eligibility"),
    ("https://www.aiub.edu/admission/scholarships", "AIUB Scholarships & Waivers"),
    ("https://www.aiub.edu/admission/international-students", "International Student Admissions"),
    ("https://www.aiub.edu/offices/oce", "Office of Controller of Examinations"),
    ("https://www.aiub.edu/contact-us", "Campus Contact & Location"),
    ("https://www.aiub.edu/research", "AIUB Research Centers & Labs"),
    ("https://www.aiub.edu/category/news-events", "AIUB Latest News & Events"),
    ("https://www.aiub.edu/Faculty-List", "AIUB Faculty Directory"),
    # FST — Faculty of Science & Technology
    ("https://www.aiub.edu/faculties/fst", "FST — Faculty of Science & Technology"),
    ("https://www.aiub.edu/faculties/fst/programs/under-graduate/bachelor-of-science-in-computer-science--engineering", "FST Curriculum — BSc in CSE"),
    ("https://www.aiub.edu/faculties/fst/programs/under-graduate/bachelor-of-science-in-data-science", "FST Curriculum — BSc in Data Science"),
    ("https://www.aiub.edu/faculties/fst/programs/under-graduate/bsc-in-computer-network--cyber-security", "FST Curriculum — BSc in CNCS"),
    ("https://www.aiub.edu/faculties/fst/programs/graduate/master-of-science-in-computer-science-msc-in-cs", "FST Curriculum — MSc in CS (MSCS)"),
    ("https://www.aiub.edu/faculty-list/faculty-of-science--technology?faculty=FACULTY+OF+SCIENCE+%26+TECHNOLOGY", "FST Faculty Members"),
    # FE — Faculty of Engineering
    ("https://www.aiub.edu/faculties/engg", "FE — Faculty of Engineering"),
    ("https://www.aiub.edu/faculties/engg/programs/under-graduate/bsc-in-eee", "FE Curriculum — BSc in EEE"),
    ("https://www.aiub.edu/faculties/engg/programs/under-graduate/bsc-in-coe", "FE Curriculum — BSc in CoE"),
    ("https://www.aiub.edu/faculties/engg/programs/under-graduate/bsc-in-ipe", "FE Curriculum — BSc in IPE"),
    ("https://www.aiub.edu/faculties/engg/programs/under-graduate/b-arch", "FE Curriculum — B.Arch (Architecture)"),
    ("https://www.aiub.edu/faculties/engg/programs/under-graduate/bachelor-of-science-in-mechanical-engineering", "FE Curriculum — BSc in Mechanical Engineering"),
    ("https://www.aiub.edu/faculties/engg/programs/graduate-programs/meee", "FE Curriculum — MEEE"),
    ("https://www.aiub.edu/faculties/engg/programs/graduate-programs/met", "FE Curriculum — MTEL / MET"),
    ("https://www.aiub.edu/faculty-list/faculty-of-engineering?faculty=FACULTY+OF+ENGINEERING", "FE Faculty Members"),
    # FBA — Faculty of Business Administration
    ("https://www.aiub.edu/faculties/fba", "FBA — Faculty of Business Administration"),
    ("https://www.aiub.edu/faculties/fba/programs/undergraduate/bachelor-of-business-administration-bba", "FBA Curriculum — BBA"),
    ("https://www.aiub.edu/faculties/fba/programs/undergraduate/bachelor-of-business-administration-bba/course-descriptions-undergraduate-program---bba", "FBA Course Descriptions — BBA"),
    ("https://www.aiub.edu/faculties/fba/programs/graduate/master-of-business-administration-regular", "FBA Curriculum — MBA"),
    ("https://www.aiub.edu/faculties/fba/programs/graduate/master-of-business-administration-regular/course-descriptions-graduate-programs---mba", "FBA Course Descriptions — MBA"),
    ("https://www.aiub.edu/faculties/fba/programs/graduate/executive-master-of-business-administration-emba", "FBA Curriculum — EMBA"),
    ("https://www.aiub.edu/faculty-list/faculty-of-business-administration?faculty=FACULTY+OF+BUSINESS+ADMINISTRATION", "FBA Faculty Members"),
    # FASS — Faculty of Arts & Social Sciences
    ("https://www.aiub.edu/faculties/fass", "FASS — Faculty of Arts & Social Sciences"),
    ("https://www.aiub.edu/faculties/fass/programs/under-graduate/ba-in-english", "FASS Curriculum — BA in English"),
    ("https://www.aiub.edu/faculties/fass/programs/under-graduate/ba-in-laws", "FASS Curriculum — LL.B (Honors)"),
    ("https://www.aiub.edu/faculties/fass/programs/under-graduate/bss-in-economics", "FASS Curriculum — BSS in Economics"),
    ("https://www.aiub.edu/faculties/fass/programs/under-graduate/ba-in-media-and-mass-communication", "FASS Curriculum — BA in MMC"),
    ("https://www.aiub.edu/faculties/fass/dept-of-english/programs/master-of-arts-in-english-program", "FASS Curriculum — MA in English"),
    ("https://www.aiub.edu/faculties/fass/programs/graduate/llm-curriculum", "FASS Curriculum — LL.M"),
    ("https://www.aiub.edu/faculties/fass/programs/graduate/masters-in-development-studies-mds", "FASS Curriculum — MDS"),
    ("https://www.aiub.edu/faculty-list/faculty-of-arts-and-social-sciences?faculty=FACULTY+OF+ARTS+AND+SOCIAL+SCIENCES", "FASS Faculty Members"),
    # FHLS — Faculty of Health & Life Sciences
    ("https://www.aiub.edu/faculties/fhls", "FHLS — Faculty of Health & Life Sciences"),
    ("https://www.aiub.edu/faculties/fhls/programs/under-graduate/b-pharm", "FHLS Curriculum — B.Pharm (Pharmacy)"),
    ("https://www.aiub.edu/faculties/fhls/programs/under-graduate/bsc-in-biochemistry-and-molecular-biology", "FHLS Curriculum — BSc in Biochemistry & Molecular Biology"),
    ("https://www.aiub.edu/faculties/fhls/programs/under-graduate/bsc-in-microbiology-curriculum", "FHLS Curriculum — BSc in Microbiology"),
    ("https://www.aiub.edu/faculties/fhls/programs/graduate-program/masters-in-public-health", "FHLS Curriculum — Master of Public Health (MPH)"),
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
    "news",
    "event",
    "events",
    "seminar",
    "workshop",
    "fair",
    "club",
    "aiub",
)

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "from", "that", "this", "what", "how", "are", "was",
        "can", "you", "tell", "about", "does", "have", "into", "your", "our", "all", "any",
        "zoro", "please", "give", "know", "need", "want", "kemon", "ki", "koto",
    }
)


def extract_clean_page_text(html: str, max_chars: int = 25000) -> tuple[str, str]:
    """Return (page_title, clean_main_text) from an official aiub.edu HTML document."""
    soup = BeautifulSoup(html, "html.parser")
    title = ""
    if soup.title and soup.title.string:
        title = " ".join(_INVISIBLE_RE.sub("", soup.title.string).split())

    container = soup.select_one("main") or soup.body or soup
    for tag in container.select("script, style, noscript, nav, footer, header, iframe, svg"):
        tag.decompose()

    raw_text = container.get_text(" ", strip=True)
    clean_text = " ".join(_INVISIBLE_RE.sub("", raw_text).split())
    return title[:200], clean_text[:max_chars]


def extract_relevant_excerpt(content: str, query: str, window: int = 850) -> str:
    """Extract the most relevant text window around matching query keywords instead of only the page header."""
    if len(content) <= window:
        return content

    tokens = [
        t.lower()
        for t in _WORD_RE.findall(query)
        if t.lower() not in _STOPWORDS and len(t) >= 2
    ]
    if not tokens:
        return content[:window]

    lower_content = content.lower()
    best_pos = 0
    best_score = -1

    # Slide over candidate hit positions for each token and pick the densest window
    hit_positions: list[int] = []
    for tok in tokens[:8]:
        idx = lower_content.find(tok)
        if idx != -1:
            hit_positions.append(idx)
            # Also check a second occurrence in case first is just in the title/intro
            idx2 = lower_content.find(tok, idx + len(tok))
            if idx2 != -1:
                hit_positions.append(idx2)

    if not hit_positions:
        return content[:window]

    for pos in hit_positions:
        start = max(0, pos - 160)
        end = min(len(content), start + window)
        chunk = lower_content[start:end]
        score = sum(1 for tok in tokens if tok in chunk)
        if score > best_score:
            best_score = score
            best_pos = start

    excerpt = content[best_pos : best_pos + window].strip()
    if best_pos > 0:
        excerpt = "..." + excerpt
    if best_pos + window < len(content):
        excerpt = excerpt + "..."
    return excerpt


def is_soft_error_page(title: str, content: str) -> bool:
    """Return True when HTML looks like an upstream ASP.NET Runtime Error or outage page."""
    low_content = (content or "").lower()
    low_title = (title or "").lower()
    if "server error in '/'" in low_content:
        return True
    if "runtime error" in low_title and len(content or "") < 400:
        return True
    return False


class AIUBKnowledgeService:
    """Crawls public aiub.edu pages and notices into SQLite for grounded AIUB answers."""

    def __init__(self, db: Database, timeout_seconds: int = 20) -> None:
        self.db = db
        self.timeout = aiohttp.ClientTimeout(total=timeout_seconds, sock_connect=10, sock_read=15)

    @staticmethod
    def _new_connector() -> aiohttp.TCPConnector:
        return aiohttp.TCPConnector(
            limit=10,
            ttl_dns_cache=300,
            family=socket.AF_INET,
            force_close=True,
        )

    async def sync_core_pages(self) -> int:
        """Concurrently fetch and store all official AIUB faculty, curriculum, admission, and directory pages."""
        connector = self._new_connector()
        sem = asyncio.Semaphore(8)
        synced = 0

        async with aiohttp.ClientSession(timeout=self.timeout, headers=_BROWSER_HEADERS, connector=connector) as session:

            async def _fetch_one(url: str, section: str) -> tuple[str, str, str, str] | None:
                async with sem:
                    try:
                        async with session.get(url) as resp:
                            if resp.status != 200:
                                logger.debug("Skipping %s (HTTP %s)", url, resp.status)
                                return None
                            html = await resp.text()
                        title, content = extract_clean_page_text(html, max_chars=25000)
                        if len(content) < 60 or is_soft_error_page(title, content):
                            return None
                        return (url, title or section, section, content)
                    except Exception:
                        logger.debug("Failed to crawl AIUB page %s", url)
                        return None

            results = await asyncio.gather(*(_fetch_one(u, sec) for u, sec in AIUB_SEED_PAGES))
            for item in results:
                if item is None:
                    continue
                url, title, section, content = item
                await self.db.upsert_knowledge_page(
                    url=url,
                    title=title,
                    section=section,
                    content=content,
                )
                synced += 1

        logger.info("AIUB Knowledge Base synced %d/%d official AIUB pages.", synced, len(AIUB_SEED_PAGES))
        return synced

    async def index_notice_page(self, url: str, title: str, published_date: str) -> str:
        """Fetch an individual AIUB notice page, store it in aiub_knowledge, and return a short excerpt."""
        excerpt = ""
        connector = self._new_connector()
        try:
            async with aiohttp.ClientSession(timeout=self.timeout, headers=_BROWSER_HEADERS, connector=connector) as session:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        ctype = (resp.headers.get("content-type") or "").lower()
                        if "text/html" in ctype:
                            html = await resp.text()
                            page_title, content = extract_clean_page_text(html, max_chars=8000)
                            if content and not is_soft_error_page(page_title, content):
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

    async def build_context_for_query(self, query: str, max_chars: int = 3600) -> str:
        """Return grounded verified AIUB memory, official curriculum, admission, faculty & notice excerpts."""
        if not query or len(query.strip()) < 3:
            return ""

        parts: list[str] = []

        try:
            mem_matches = await self.db.search_verified_memory(query, limit=3)
            for m in mem_matches:
                tag = "Permanent Verified Memory" if m.get("scope") == "permanent" else f"Verified Cache (expires {m.get('expires_at')})"
                src = f" — Source: {m['source_url']}" if m.get("source_url") else ""
                parts.append(f"[{tag} — {m['topic']}]\n{m['fact']}{src}")
        except Exception:
            logger.debug("Could not query verified AIUB memory table")

        matches = await self.db.search_knowledge(query, limit=4)
        for item in matches:
            snippet = extract_relevant_excerpt(item["content"], query, window=850)
            parts.append(f"[{item['section']} — {item['title']}] ({item['url']})\n{snippet}")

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

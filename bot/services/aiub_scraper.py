"""Scraper for the official AIUB noticeboard and downloadable exam seat plans."""

from __future__ import annotations

import logging
import re
import socket
from typing import Any
from urllib.parse import urljoin

import aiohttp
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

_SEAT_PLAN_KEYWORDS = (
    "seat plan",
    "seating plan",
    "exam room",
    "midterm exam",
    "final exam",
    "special exam",
    "room allocation",
)

_EXAM_TYPE_RE = re.compile(r"\b(mid[\s-]?term|final|special)\b", re.IGNORECASE)
_SEMESTER_RE = re.compile(r"\b(spring|summer|fall)\s*(?:20\d{2}(?:\s*[-–]\s*\d{2,4})?)", re.IGNORECASE)
_INVISIBLE_CHARS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")


def _clean_text(text: str) -> str:
    stripped = _INVISIBLE_CHARS_RE.sub("", text or "")
    return " ".join(stripped.split())


def is_seat_plan_title(title: str) -> bool:
    lower = title.lower()
    return any(kw in lower for kw in _SEAT_PLAN_KEYWORDS)


def detect_exam_metadata(title: str) -> tuple[str, str]:
    """Infer (semester, exam_type) from a notice title when possible."""
    sem_match = _SEMESTER_RE.search(title)
    semester = _clean_text(sem_match.group(0)) if sem_match else "Current Semester"

    exam_match = _EXAM_TYPE_RE.search(title)
    if exam_match:
        raw = exam_match.group(1).lower().replace("-", "").replace(" ", "")
        exam_type = "Midterm" if raw.startswith("mid") else raw.capitalize()
    else:
        exam_type = "Exam"
    return semester, exam_type


class AIUBNoticeScraper:
    """Fetches public notices from the official AIUB website."""

    def __init__(
        self,
        notices_url: str,
        news_url: str = "https://www.aiub.edu/category/news-events",
        timeout_seconds: int = 25,
    ) -> None:
        self.notices_url = notices_url
        self.news_url = news_url
        self.timeout = aiohttp.ClientTimeout(total=timeout_seconds, sock_connect=10, sock_read=20)
        self._headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            # IPv4-only + force_close prevents stale IIS keep-alive SocketTimeoutErrors from Render Frankfurt
            connector = aiohttp.TCPConnector(
                limit=10,
                ttl_dns_cache=300,
                family=socket.AF_INET,
                force_close=True,
            )
            self._session = aiohttp.ClientSession(
                timeout=self.timeout,
                headers=self._headers,
                connector=connector,
            )
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

    async def _fetch_html(self, url: str) -> str:
        """Fetch HTML with automatic stale-socket recovery and 1 retry on transient timeouts."""
        last_exc: Exception | None = None
        for attempt in range(2):
            session = await self._get_session()
            try:
                async with session.get(url) as resp:
                    resp.raise_for_status()
                    return await resp.text()
            except (TimeoutError, aiohttp.ClientError) as exc:
                last_exc = exc
                # Reset the pooled session in case a keep-alive socket went stale
                await self.close()
                if attempt == 0:
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    async def fetch_notices(self, limit: int = 20) -> list[dict[str, Any]]:
        """Fetch latest notices from AIUB's public noticeboard with multi-endpoint failover."""
        fallback_urls = [self.notices_url]
        if "www.aiub.edu/category/notices" in self.notices_url:
            fallback_urls.append("https://aiub.edu/category/notices")
            fallback_urls.append("https://www.aiub.edu/category/notices?pageNo=1&pageSize=10")

        last_exc: Exception | None = None
        for url in fallback_urls:
            try:
                html = await self._fetch_html(url)
                parsed = self.parse_notice_list_html(html, base_url=self.notices_url, limit=limit)
                if parsed:
                    return parsed
            except (TimeoutError, aiohttp.ClientError) as exc:
                last_exc = exc
                continue
        if last_exc is not None:
            raise last_exc
        return []

    async def fetch_news(self, limit: int = 15) -> list[dict[str, Any]]:
        """Fetch latest official AIUB News & Events articles using the pooled HTTP session."""
        html = await self._fetch_html(self.news_url)
        return self.parse_news_list_html(html, base_url=self.news_url, limit=limit)

    @staticmethod
    def parse_news_list_html(html: str, base_url: str, limit: int = 15) -> list[dict[str, Any]]:
        """Parse official aiub.edu/category/news-events article cards."""
        soup = BeautifulSoup(html, "html.parser")
        container = soup.select_one("main") or soup
        articles = container.select("article.lqd-lp, article.post, article")
        items: list[dict[str, Any]] = []
        seen_urls: set[str] = set()

        for art in articles:
            link_el = art.select_one("h2 a[href], h3 a[href], a[href]")
            if not link_el:
                continue
            href = (link_el.get("href") or "").strip()
            if not href or href in ("/", "#"):
                continue
            full_url = urljoin(base_url, href).rstrip("/")
            if full_url in seen_urls or full_url == base_url.rstrip("/"):
                continue

            title_el = art.select_one("h2, h3, h4, .lqd-lp-title")
            title = _clean_text(title_el.get_text(" ", strip=True)) if title_el else _clean_text(link_el.get_text(" ", strip=True))
            if not title or len(title) < 8:
                continue

            date_el = art.select_one("time, .lqd-lp-date, .date")
            date_text = _clean_text(date_el.get_text(" ", strip=True)) if date_el else ""
            if not date_text:
                m = re.search(
                    r"\b(?:\d{1,2}\s+[A-Za-z]{3,9},?\s+20\d{2}|[A-Za-z]{3,9}\s+\d{1,2},?\s+20\d{2})\b",
                    _clean_text(art.get_text(" ", strip=True)),
                )
                date_text = m.group(0) if m else "AIUB News"

            seen_urls.add(full_url)
            items.append(
                {
                    "title": title[:240],
                    "url": full_url,
                    "published_date": date_text[:60],
                    "category": "AIUB News & Events",
                    "is_seat_plan": False,
                }
            )
            if len(items) >= limit:
                break
        return items

    @staticmethod
    def parse_notice_list_html(html: str, base_url: str, limit: int = 20) -> list[dict[str, Any]]:
        soup = BeautifulSoup(html, "html.parser")
        notices: list[dict[str, Any]] = []
        seen_urls: set[str] = set()

        # Primary parser: matches live AIUB .notification cards inside <main>
        container = soup.select_one("main") or soup
        cards = container.select("div.notification")
        if cards:
            for card in cards:
                link_el = card.find_parent("a", href=True) or card.select_one("a[href]")
                if not link_el:
                    continue
                href = (link_el.get("href") or "").strip()
                if not href or href in ("/", "#"):
                    continue

                full_url = urljoin(base_url, href).rstrip("/")
                if full_url in seen_urls:
                    continue

                title_el = card.select_one("h2.title, h3.title, .title")
                desc_el = card.select_one("p.desc, .desc")
                date_el = card.select_one(".date-custom, .date")

                title = _clean_text(title_el.get_text(" ", strip=True)) if title_el else ""
                desc = _clean_text(desc_el.get_text(" ", strip=True)) if desc_el else ""
                published_date = _clean_text(date_el.get_text(" ", strip=True)) if date_el else "Official Notice"

                # Use desc when title is ellipsis-truncated and desc adds real info
                if title.endswith("...") and desc and len(desc) > len(title):
                    display_title = desc
                else:
                    display_title = title or desc

                if len(display_title) < 6:
                    continue

                seen_urls.add(full_url)
                combined_for_check = f"{title} {desc}"
                seat_flag = is_seat_plan_title(combined_for_check)

                notices.append(
                    {
                        "title": display_title[:240],
                        "url": full_url,
                        "published_date": published_date,
                        "category": "Exam Seat Plan" if seat_flag else "AIUB Notice",
                        "is_seat_plan": seat_flag,
                    }
                )
                if len(notices) >= limit:
                    break
            return notices

        # Fallback parser for simpler/archived HTML notice lists
        for anchor in container.select("a[href]"):
            href = (anchor.get("href") or "").strip()
            title = _clean_text(anchor.get_text(" ", strip=True))
            if not href or len(title) < 12:
                continue

            full_url = urljoin(base_url, href).rstrip("/")
            if full_url in seen_urls or full_url == base_url.rstrip("/"):
                continue

            lower_url = full_url.lower()
            if not (
                "aiub.edu" in lower_url
                and (
                    "/notice" in lower_url
                    or "/files/" in lower_url
                    or lower_url.endswith(".pdf")
                    or any(k in title.lower() for k in ("notice", "exam", "semester", "registration", "seat", "holiday"))
                )
            ):
                continue

            seen_urls.add(full_url)
            parent_text = _clean_text(anchor.parent.get_text(" ", strip=True)) if anchor.parent else ""
            date_match = re.search(
                r"\b(?:\d{1,2}\s+[A-Za-z]{3,9},?\s+20\d{2}|[A-Za-z]{3,9}\s+\d{1,2},?\s+20\d{2}|20\d{2}-\d{2}-\d{2})\b",
                parent_text,
            )
            published_date = date_match.group(0) if date_match else "Official Notice"
            seat_flag = is_seat_plan_title(title)

            notices.append(
                {
                    "title": title[:240],
                    "url": full_url,
                    "published_date": published_date,
                    "category": "Exam Seat Plan" if seat_flag else "AIUB Notice",
                    "is_seat_plan": seat_flag,
                }
            )
            if len(notices) >= limit:
                break

        return notices

    async def find_downloadable_attachments(self, notice_url: str) -> list[tuple[str, str]]:
        """Inspect a notice page and return list of (filename, url) for PDF/XLSX/CSV files."""
        clean_lower = notice_url.lower().split("?")[0]
        if clean_lower.endswith((".pdf", ".xlsx", ".csv")):
            return [(clean_lower.rsplit("/", 1)[-1], notice_url)]

        session = await self._get_session()
        async with session.get(notice_url) as resp:
            resp.raise_for_status()
            ctype = (resp.headers.get("content-type") or "").lower()
            if "application/pdf" in ctype:
                return [("notice.pdf", notice_url)]
            html = await resp.text()

        return self.extract_attachment_links_from_html(html, base_url=notice_url)

    @staticmethod
    def extract_attachment_links_from_html(html: str, base_url: str) -> list[tuple[str, str]]:
        """Extract downloadable PDF/XLSX/CSV links from anchors, iframes, embeds, and objects."""
        soup = BeautifulSoup(html, "html.parser")
        container = soup.select_one("main") or soup
        files: list[tuple[str, str]] = []
        seen: set[str] = set()

        candidates: list[tuple[str, str]] = []
        for a in container.select("a[href]"):
            candidates.append((_clean_text(a.get_text(" ", strip=True)), (a.get("href") or "").strip()))
        for el in container.select("iframe[src], embed[src]"):
            candidates.append(("", (el.get("src") or "").strip()))
        for el in container.select("object[data]"):
            candidates.append(("", (el.get("data") or "").strip()))

        for label, raw_href in candidates:
            if not raw_href:
                continue
            full_url = urljoin(base_url, raw_href)
            lower = full_url.lower().split("?")[0].split("#")[0]
            if lower.endswith((".pdf", ".xlsx", ".csv")) and full_url not in seen:
                seen.add(full_url)
                filename = full_url.split("?")[0].split("#")[0].rsplit("/", 1)[-1] or "notice.pdf"
                display = label if (label and len(label) >= 4 and label.lower() != "download") else filename
                files.append((display[:120], full_url))
        return files

    async def download_bytes(self, url: str, max_bytes: int = 15 * 1024 * 1024) -> bytes:
        session = await self._get_session()
        async with session.get(url) as resp:
            resp.raise_for_status()
            data = await resp.read()
            if len(data) > max_bytes:
                raise ValueError("Remote attachment exceeds maximum allowed size (15 MB).")
            return data

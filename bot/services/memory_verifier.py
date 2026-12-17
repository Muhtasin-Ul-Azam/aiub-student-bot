"""Strict 3-tier verification pipeline and persistent seed storage for AIUB Student Bot memory."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bot.services.privacy import check_ai_prompt_privacy

if TYPE_CHECKING:
    from bot.services.database import Database

SEED_MEMORY_PATH = Path(__file__).resolve().parent.parent / "data" / "aiub_verified_memory.json"

_CLAIM_TOKEN_RE = re.compile(r"[a-zA-Z0-9\u0980-\u09FF]{2,}(?:\.[0-9]+)?")
_NUMBER_TOKEN_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "from", "that", "this", "what", "how", "are", "was",
        "were", "will", "have", "has", "had", "into", "your", "our", "all", "any", "is",
        "in", "on", "at", "to", "of", "by", "as", "or", "an", "be", "it", "its",
        "aiub", "university", "student", "students", "remember", "fact", "note",
    }
)
_RUMOR_PATTERNS = (
    re.compile(r"\b(trust me bro|heard from a friend|unconfirmed rumor|rumour has it|maybe fake)\b", re.I),
    re.compile(r"^(asdf|qwerty|test123+|lorem ipsum)\b", re.I),
)


@dataclass(frozen=True)
class VerificationResult:
    status: str  # 'verified' | 'pending' | 'rejected'
    reason: str
    corroborated_url: str | None = None


def _significant_tokens(text: str) -> set[str]:
    return {
        tok.lower()
        for tok in _CLAIM_TOKEN_RE.findall(text or "")
        if tok.lower() not in _STOPWORDS and (len(tok) >= 3 or tok.isdigit())
    }


def _numeric_tokens(text: str) -> set[str]:
    return set(_NUMBER_TOKEN_RE.findall(text or ""))


async def verify_aiub_fact(
    db: Database,
    *,
    topic: str,
    fact: str,
    source_url: str | None = None,
    is_admin_or_creator: bool = False,
) -> VerificationResult:
    """Verify submitted AIUB information before admitting it to trusted bot memory.

    Pipeline:
    1. Privacy filter (reject student IDs, credentials, personal grades/records).
    2. Quality & source URL sanity check (reject empty/spam/rumors or malformed URLs).
    3. Duplicate detection against existing verified memory.
    4. Cross-check against official aiub.edu Knowledge Base pages & official notices.
    5. Admin/creator fast-path or hold as 'pending' for human verification (never leaked unverified).
    """
    clean_topic = " ".join((topic or "").split()).strip()
    clean_fact = " ".join((fact or "").split()).strip()
    clean_url = (source_url or "").strip() or None

    if len(clean_topic) < 2 or len(clean_fact) < 10 or len(clean_fact) > 1000:
        return VerificationResult(
            status="rejected",
            reason="Topic must be at least 2 characters and fact must be between 10 and 1,000 characters.",
        )

    if clean_url is not None and not clean_url.startswith(("https://", "http://")):
        return VerificationResult(
            status="rejected",
            reason="Source URL must start with https:// or http://.",
        )

    privacy_check = check_ai_prompt_privacy(f"{clean_topic} {clean_fact}")
    if not privacy_check.allowed:
        return VerificationResult(
            status="rejected",
            reason=f"Privacy guardrail blocked submission: {privacy_check.reason}",
        )

    if not is_admin_or_creator:
        for pat in _RUMOR_PATTERNS:
            if pat.search(clean_fact):
                return VerificationResult(
                    status="rejected",
                    reason="Rejected unverified rumor/test phrase. Provide concrete verifiable AIUB information.",
                )

    # Duplicate check against active verified memory
    existing = await db.search_verified_memory(f"{clean_topic} {clean_fact}", limit=8)
    claim_tokens = _significant_tokens(clean_fact)
    for row in existing:
        row_fact_norm = " ".join((row.get("fact") or "").lower().split())
        if row_fact_norm == clean_fact.lower():
            return VerificationResult(
                status="rejected",
                reason="Duplicate entry: this verified AIUB fact is already saved in memory.",
            )
        row_tokens = _significant_tokens(row.get("fact") or "")
        if claim_tokens and row_tokens:
            union_len = len(claim_tokens | row_tokens)
            if union_len and (len(claim_tokens & row_tokens) / union_len) >= 0.85:
                return VerificationResult(
                    status="rejected",
                    reason=f"Duplicate entry: closely matches existing verified memory #{row.get('id')}.",
                )

    # Official aiub.edu Knowledge Base & Noticeboard corroboration
    if claim_tokens:
        claim_numbers = _numeric_tokens(clean_fact)
        kb_candidates = await db.search_knowledge(f"{clean_topic} {clean_fact}", limit=5)
        notice_candidates = await db.get_recent_notices(limit=10, keyword=clean_topic)
        best_ratio = 0.0
        best_title = ""
        best_url: str | None = None

        candidates: list[tuple[str, str, str]] = [
            (c.get("title", ""), c.get("url", ""), f"{c.get('title', '')} {c.get('content', '')}")
            for c in kb_candidates
        ]
        for n in notice_candidates:
            candidates.append((n.get("title", ""), n.get("url", ""), f"{n.get('title', '')} {n.get('published_date', '')}"))

        for title, url, body in candidates:
            body_l = body.lower()
            if claim_numbers and not all(num in body_l for num in claim_numbers):
                continue
            matched = sum(1 for tok in claim_tokens if tok in body_l)
            ratio = matched / len(claim_tokens)
            if ratio > best_ratio:
                best_ratio = ratio
                best_title = title
                best_url = url or None

        if len(claim_tokens) >= 2 and best_ratio >= 0.60:
            return VerificationResult(
                status="verified",
                reason=f"Auto-verified against official aiub.edu data ({best_title[:80]}).",
                corroborated_url=best_url or clean_url,
            )

    if is_admin_or_creator:
        return VerificationResult(
            status="verified",
            reason="Verified directly by bot creator / server administrator.",
            corroborated_url=clean_url,
        )

    return VerificationResult(
        status="pending",
        reason=(
            "Saved to verification queue (`pending`). Could not auto-verify against cached aiub.edu pages — "
            "it will remain hidden until verified by the bot creator or a server admin."
        ),
        corroborated_url=clean_url,
    )


def load_permanent_memory_seed(path: Path = SEED_MEMORY_PATH) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_permanent_memory_seed(records: list[dict[str, Any]], path: Path = SEED_MEMORY_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clean_rows = [
        {
            "topic": str(r.get("topic") or "").strip(),
            "fact": str(r.get("fact") or "").strip(),
            "source_url": r.get("source_url"),
            "verification_note": r.get("verification_note"),
        }
        for r in records
        if r.get("scope") == "permanent" and r.get("status") == "verified"
    ]
    path.write_text(json.dumps(clean_rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

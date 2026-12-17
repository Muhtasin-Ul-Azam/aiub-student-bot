"""Async SQLite persistence layer with encrypted student records and exam seat plans."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from bot.services.crypto import RecordCrypto


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _utc_today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _normalize_exam_type(exam_type: str) -> str:
    cleaned = exam_type.strip().lower().replace("-", "").replace(" ", "")
    if cleaned.startswith("mid"):
        return "Midterm"
    if cleaned.startswith("fin"):
        return "Final"
    if cleaned.startswith("spec"):
        return "Special"
    return exam_type.strip() or "Exam"


@dataclass(frozen=True)
class StudentRecord:
    discord_user_id: int
    record_type: str
    semester: str
    imported_at: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class SeatPlanMeta:
    id: int
    semester: str
    exam_type: str
    source: str
    notice_url: str | None
    revision_date: str
    status: str
    uploaded_by: int | None
    created_at: str
    conflict_notes: str | None


@dataclass(frozen=True)
class SeatAssignment:
    course: str
    exam_date: str
    time_slot: str
    building: str
    room: str
    seat_number: str | None
    semester: str
    exam_type: str
    revision_date: str
    source: str
    notice_url: str | None


class Database:
    """Async SQLite database wrapper with WAL concurrency and transactional writes."""

    def __init__(self, db_path: Path, crypto: RecordCrypto) -> None:
        self._db_path = db_path
        self._crypto = crypto
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA foreign_keys = ON;")
        await self._conn.execute("PRAGMA journal_mode = WAL;")
        await self._conn.execute("PRAGMA synchronous = NORMAL;")
        await self._conn.execute("PRAGMA temp_store = MEMORY;")
        await self._conn.execute("PRAGMA cache_size = -16000;")
        await self._conn.execute("PRAGMA busy_timeout = 5000;")
        await self._init_schema()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected.")
        return self._conn

    async def _init_schema(self) -> None:
        await self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS verified_students (
                discord_user_id INTEGER PRIMARY KEY,
                student_id_hash TEXT NOT NULL,
                student_id_encrypted TEXT NOT NULL,
                verified_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS student_records (
                discord_user_id INTEGER NOT NULL,
                record_type TEXT NOT NULL CHECK(record_type IN ('grades', 'schedule')),
                semester TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                encrypted_payload TEXT NOT NULL,
                PRIMARY KEY (discord_user_id, record_type)
            );

            CREATE TABLE IF NOT EXISTS seat_plans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                semester TEXT NOT NULL,
                exam_type TEXT NOT NULL,
                source TEXT NOT NULL,
                notice_url TEXT,
                revision_date TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('published', 'pending_review', 'archived')),
                uploaded_by INTEGER,
                created_at TEXT NOT NULL,
                conflict_notes TEXT
            );

            CREATE TABLE IF NOT EXISTS seat_assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plan_id INTEGER NOT NULL REFERENCES seat_plans(id) ON DELETE CASCADE,
                student_id_hash TEXT,
                id_range_start TEXT,
                id_range_end TEXT,
                course TEXT NOT NULL,
                exam_date TEXT NOT NULL,
                time_slot TEXT NOT NULL,
                building TEXT NOT NULL,
                room TEXT NOT NULL,
                seat_number TEXT,
                is_ambiguous INTEGER NOT NULL DEFAULT 0,
                raw_row TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_seat_assignments_hash
                ON seat_assignments(plan_id, student_id_hash);

            CREATE TABLE IF NOT EXISTS notices_cache (
                url TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                published_date TEXT NOT NULL,
                category TEXT NOT NULL,
                is_seat_plan INTEGER NOT NULL DEFAULT 0,
                pdf_urls TEXT,
                fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notice_subscriptions (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chat_channels (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS bot_nicknames (
                scope_key TEXT PRIMARY KEY,
                nickname TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS dm_notice_subscribers (
                discord_user_id INTEGER PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS aiub_knowledge (
                url TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                section TEXT NOT NULL,
                content TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS verification_submissions (
                discord_user_id INTEGER PRIMARY KEY,
                discord_username TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('pending', 'approved', 'rejected', 'resubmit_requested', 'withdrawn', 'expired')),
                front_blob_path TEXT,
                back_blob_path TEXT,
                wrapped_key_b64 TEXT,
                front_iv_b64 TEXT,
                back_iv_b64 TEXT,
                oauth_access_token_enc TEXT,
                note TEXT,
                submitted_at TEXT NOT NULL,
                expires_at TEXT,
                reviewed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS guild_verification_config (
                guild_id INTEGER PRIMARY KEY,
                verified_role_id INTEGER,
                verify_channel_id INTEGER,
                require_verified_role INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS verification_otps (
                discord_user_id INTEGER PRIMARY KEY,
                email_hash TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS image_usage (
                discord_user_id INTEGER NOT NULL,
                usage_date TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (discord_user_id, usage_date)
            );

            CREATE TABLE IF NOT EXISTS bot_aiub_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic TEXT NOT NULL,
                fact TEXT NOT NULL,
                scope TEXT NOT NULL,
                status TEXT NOT NULL,
                source_url TEXT,
                verification_note TEXT,
                submitted_by INTEGER,
                submitted_by_name TEXT,
                verified_by INTEGER,
                expires_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_aiub_memory_status ON bot_aiub_memory(status, expires_at);
            """
        )
        await self.conn.commit()
        # Safe online migration for existing DBs missing pdf_urls column
        cur = await self.conn.execute("PRAGMA table_info(notices_cache)")
        cols = {row["name"] for row in await cur.fetchall()}
        if "pdf_urls" not in cols:
            await self.conn.execute("ALTER TABLE notices_cache ADD COLUMN pdf_urls TEXT")
            await self.conn.commit()
        # Safe online migration for multi-server target_guild_id on verification_submissions
        vcur = await self.conn.execute("PRAGMA table_info(verification_submissions)")
        vcols = {row["name"] for row in await vcur.fetchall()}
        if "target_guild_id" not in vcols:
            await self.conn.execute("ALTER TABLE verification_submissions ADD COLUMN target_guild_id INTEGER")
            await self.conn.commit()

    # ------------------------------------------------------------------
    # Student Verification & Private Encrypted Records
    # ------------------------------------------------------------------

    async def set_verified_student(self, discord_user_id: int, student_id: str) -> None:
        id_hash = self._crypto.hash_student_id(student_id)
        encrypted = self._crypto.encrypt_text(student_id)
        await self.conn.execute(
            """
            INSERT INTO verified_students (discord_user_id, student_id_hash, student_id_encrypted, verified_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(discord_user_id) DO UPDATE SET
                student_id_hash = excluded.student_id_hash,
                student_id_encrypted = excluded.student_id_encrypted,
                verified_at = excluded.verified_at
            """,
            (discord_user_id, id_hash, encrypted, _utc_now_iso()),
        )
        await self.conn.commit()

    async def get_verified_student_id(self, discord_user_id: int) -> str | None:
        cursor = await self.conn.execute(
            "SELECT student_id_encrypted FROM verified_students WHERE discord_user_id = ?",
            (discord_user_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return self._crypto.decrypt_text(row["student_id_encrypted"])

    async def save_student_record(
        self,
        discord_user_id: int,
        record_type: str,
        semester: str,
        payload: dict[str, Any],
    ) -> str:
        imported_at = _utc_now_iso()
        encrypted = self._crypto.encrypt_json(payload)
        await self.conn.execute(
            """
            INSERT INTO student_records (discord_user_id, record_type, semester, imported_at, encrypted_payload)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(discord_user_id, record_type) DO UPDATE SET
                semester = excluded.semester,
                imported_at = excluded.imported_at,
                encrypted_payload = excluded.encrypted_payload
            """,
            (discord_user_id, record_type, semester, imported_at, encrypted),
        )
        await self.conn.commit()
        return imported_at

    async def get_student_record(self, discord_user_id: int, record_type: str) -> StudentRecord | None:
        cursor = await self.conn.execute(
            """
            SELECT discord_user_id, record_type, semester, imported_at, encrypted_payload
            FROM student_records
            WHERE discord_user_id = ? AND record_type = ?
            """,
            (discord_user_id, record_type),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return StudentRecord(
            discord_user_id=row["discord_user_id"],
            record_type=row["record_type"],
            semester=row["semester"],
            imported_at=row["imported_at"],
            payload=self._crypto.decrypt_json(row["encrypted_payload"]),
        )

    async def delete_all_student_data(self, discord_user_id: int) -> tuple[int, int]:
        rec_cur = await self.conn.execute(
            "DELETE FROM student_records WHERE discord_user_id = ?",
            (discord_user_id,),
        )
        ver_cur = await self.conn.execute(
            "DELETE FROM verified_students WHERE discord_user_id = ?",
            (discord_user_id,),
        )
        await self.conn.commit()
        return rec_cur.rowcount, ver_cur.rowcount

    # ------------------------------------------------------------------
    # Exam Seat Plans & Approval Workflow
    # ------------------------------------------------------------------

    async def create_seat_plan(
        self,
        semester: str,
        exam_type: str,
        source: str,
        revision_date: str,
        rows: list[dict[str, Any]],
        uploaded_by: int | None,
        notice_url: str | None = None,
        force_pending: bool = False,
    ) -> tuple[int, str, list[str]]:
        """Insert a seat plan atomically. Holds for admin review if ambiguous or conflicting."""
        norm_exam_type = _normalize_exam_type(exam_type)
        notes: list[str] = []

        cursor = await self.conn.execute(
            """
            SELECT id, revision_date, source FROM seat_plans
            WHERE lower(semester) = lower(?) AND lower(exam_type) = lower(?) AND status = 'published'
            """,
            (semester, norm_exam_type),
        )
        existing = await cursor.fetchall()
        if existing:
            notes.append(
                f"Conflicting revision: {len(existing)} published plan(s) already exist for "
                f"{semester} {norm_exam_type} (latest rev: {existing[0]['revision_date']})."
            )

        ambiguous_count = sum(1 for r in rows if r.get("is_ambiguous"))
        if ambiguous_count > 0:
            notes.append(f"{ambiguous_count} row(s) flagged as ambiguous during parsing.")

        if force_pending and not notes:
            notes.append("Marked for manual admin review before publishing.")

        status = "pending_review" if (notes or force_pending) else "published"
        conflict_notes = " ".join(notes) if notes else None

        try:
            plan_cur = await self.conn.execute(
                """
                INSERT INTO seat_plans
                    (semester, exam_type, source, notice_url, revision_date, status, uploaded_by, created_at, conflict_notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    semester,
                    norm_exam_type,
                    source,
                    notice_url,
                    revision_date,
                    status,
                    uploaded_by,
                    _utc_now_iso(),
                    conflict_notes,
                ),
            )
            plan_id = int(plan_cur.lastrowid)

            batch = [
                (
                    plan_id,
                    self._crypto.hash_student_id(row["student_id"]) if row.get("student_id") else None,
                    row.get("id_range_start"),
                    row.get("id_range_end"),
                    row.get("course", "Unknown Course"),
                    row.get("exam_date", "TBA"),
                    row.get("time_slot", "TBA"),
                    row.get("building", "TBA"),
                    row.get("room", "TBA"),
                    row.get("seat_number"),
                    1 if row.get("is_ambiguous") else 0,
                    row.get("raw_row"),
                )
                for row in rows
            ]
            await self.conn.executemany(
                """
                INSERT INTO seat_assignments
                    (plan_id, student_id_hash, id_range_start, id_range_end,
                     course, exam_date, time_slot, building, room, seat_number,
                     is_ambiguous, raw_row)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                batch,
            )
            await self.conn.commit()
            return plan_id, status, notes
        except Exception:
            await self.conn.rollback()
            raise

    async def approve_seat_plan(self, plan_id: int) -> SeatPlanMeta | None:
        """Approve a pending seat plan and archive older conflicting published plans."""
        cursor = await self.conn.execute("SELECT * FROM seat_plans WHERE id = ?", (plan_id,))
        row = await cursor.fetchone()
        if row is None:
            return None

        await self.conn.execute(
            """
            UPDATE seat_plans SET status = 'archived'
            WHERE lower(semester) = lower(?) AND lower(exam_type) = lower(?)
              AND status = 'published' AND id != ?
            """,
            (row["semester"], row["exam_type"], plan_id),
        )
        await self.conn.execute(
            "UPDATE seat_plans SET status = 'published' WHERE id = ?",
            (plan_id,),
        )
        await self.conn.commit()
        return SeatPlanMeta(
            id=row["id"],
            semester=row["semester"],
            exam_type=row["exam_type"],
            source=row["source"],
            notice_url=row["notice_url"],
            revision_date=row["revision_date"],
            status="published",
            uploaded_by=row["uploaded_by"],
            created_at=row["created_at"],
            conflict_notes=row["conflict_notes"],
        )

    async def delete_seat_plan(self, plan_id: int) -> bool:
        """Delete a seat plan and all of its cascaded seat assignments."""
        cur = await self.conn.execute("DELETE FROM seat_plans WHERE id = ?", (plan_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    async def list_seat_plans(self, status: str | None = None) -> list[SeatPlanMeta]:
        if status:
            cursor = await self.conn.execute(
                "SELECT * FROM seat_plans WHERE status = ? ORDER BY id DESC LIMIT 20",
                (status,),
            )
        else:
            cursor = await self.conn.execute("SELECT * FROM seat_plans ORDER BY id DESC LIMIT 20")
        rows = await cursor.fetchall()
        return [
            SeatPlanMeta(
                id=r["id"],
                semester=r["semester"],
                exam_type=r["exam_type"],
                source=r["source"],
                notice_url=r["notice_url"],
                revision_date=r["revision_date"],
                status=r["status"],
                uploaded_by=r["uploaded_by"],
                created_at=r["created_at"],
                conflict_notes=r["conflict_notes"],
            )
            for r in rows
        ]

    async def find_seat_assignments(
        self,
        student_id: str,
        exam_type: str | None = None,
    ) -> list[SeatAssignment]:
        """Find confirmed, non-ambiguous published exam seat assignments for a student ID."""
        sid_hash = self._crypto.hash_student_id(student_id)
        normalized_id = student_id.strip()

        query = """
            SELECT a.*, p.semester, p.exam_type, p.revision_date, p.source, p.notice_url
            FROM seat_assignments a
            JOIN seat_plans p ON p.id = a.plan_id
            WHERE p.status = 'published'
              AND a.is_ambiguous = 0
              AND (
                    a.student_id_hash = ?
                 OR (a.id_range_start IS NOT NULL AND a.id_range_end IS NOT NULL)
              )
        """
        params: list[Any] = [sid_hash]
        if exam_type:
            query += " AND lower(p.exam_type) = lower(?)"
            params.append(_normalize_exam_type(exam_type))
        query += " ORDER BY a.exam_date ASC, a.time_slot ASC"

        cursor = await self.conn.execute(query, params)
        rows = await cursor.fetchall()

        results: list[SeatAssignment] = []
        for r in rows:
            matched = r["student_id_hash"] == sid_hash
            if not matched and r["id_range_start"] and r["id_range_end"]:
                matched = _id_in_range(normalized_id, r["id_range_start"], r["id_range_end"])
            if matched:
                results.append(
                    SeatAssignment(
                        course=r["course"],
                        exam_date=r["exam_date"],
                        time_slot=r["time_slot"],
                        building=r["building"],
                        room=r["room"],
                        seat_number=r["seat_number"],
                        semester=r["semester"],
                        exam_type=r["exam_type"],
                        revision_date=r["revision_date"],
                        source=r["source"],
                        notice_url=r["notice_url"],
                    )
                )
        return results

    # ------------------------------------------------------------------
    # Notices Cache & Subscriptions
    # ------------------------------------------------------------------

    async def has_cached_notices(self) -> bool:
        cursor = await self.conn.execute("SELECT 1 FROM notices_cache LIMIT 1")
        return (await cursor.fetchone()) is not None

    async def upsert_notices(self, notices: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Insert notices oldest-first so newest notices always have the highest rowid.

        Returns newly discovered notices in newest-first order.
        """
        new_items: list[dict[str, Any]] = []
        now = _utc_now_iso()
        # Scraper returns newest-first; insert reversed so newest gets highest rowid
        for item in reversed(notices):
            cursor = await self.conn.execute("SELECT url FROM notices_cache WHERE url = ?", (item["url"],))
            if await cursor.fetchone() is None:
                await self.conn.execute(
                    """
                    INSERT INTO notices_cache (url, title, published_date, category, is_seat_plan, fetched_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["url"],
                        item["title"],
                        item.get("published_date", ""),
                        item.get("category", "General"),
                        1 if item.get("is_seat_plan") else 0,
                        now,
                    ),
                )
                new_items.append(item)
        await self.conn.commit()
        new_items.reverse()
        return new_items

    async def update_notice_pdfs(self, url: str, pdfs: list[tuple[str, str]]) -> None:
        serialized = json.dumps([{"label": lbl, "url": u} for lbl, u in pdfs], ensure_ascii=False)
        await self.conn.execute(
            "UPDATE notices_cache SET pdf_urls = ? WHERE url = ?",
            (serialized, url),
        )
        await self.conn.commit()

    async def get_recent_notices(self, limit: int = 10, keyword: str | None = None) -> list[dict[str, Any]]:
        if keyword:
            like = f"%{keyword.lower()}%"
            cursor = await self.conn.execute(
                """
                SELECT url, title, published_date, category, is_seat_plan, pdf_urls, fetched_at
                FROM notices_cache
                WHERE lower(title) LIKE ? OR lower(category) LIKE ?
                ORDER BY rowid DESC LIMIT ?
                """,
                (like, like, limit),
            )
        else:
            cursor = await self.conn.execute(
                """
                SELECT url, title, published_date, category, is_seat_plan, pdf_urls, fetched_at
                FROM notices_cache
                ORDER BY rowid DESC LIMIT ?
                """,
                (limit,),
            )
        rows = await cursor.fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            raw_pdfs = item.get("pdf_urls")
            try:
                item["pdfs"] = json.loads(raw_pdfs) if raw_pdfs else []
            except Exception:
                item["pdfs"] = []
            results.append(item)
        return results

    async def set_notice_subscription(self, guild_id: int, channel_id: int) -> None:
        await self.conn.execute(
            """
            INSERT INTO notice_subscriptions (guild_id, channel_id)
            VALUES (?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id
            """,
            (guild_id, channel_id),
        )
        await self.conn.commit()

    async def get_notice_subscriptions(self) -> list[tuple[int, int]]:
        cursor = await self.conn.execute("SELECT guild_id, channel_id FROM notice_subscriptions")
        rows = await cursor.fetchall()
        return [(int(r["guild_id"]), int(r["channel_id"])) for r in rows]

    # ------------------------------------------------------------------
    # Dedicated Open Chat Channels per Guild
    # ------------------------------------------------------------------

    async def set_chat_channel(self, guild_id: int, channel_id: int) -> None:
        await self.conn.execute(
            """
            INSERT INTO chat_channels (guild_id, channel_id)
            VALUES (?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id
            """,
            (guild_id, channel_id),
        )
        await self.conn.commit()

    async def clear_chat_channel(self, guild_id: int) -> None:
        await self.conn.execute("DELETE FROM chat_channels WHERE guild_id = ?", (guild_id,))
        await self.conn.commit()

    async def get_chat_channel(self, guild_id: int) -> int | None:
        cursor = await self.conn.execute("SELECT channel_id FROM chat_channels WHERE guild_id = ?", (guild_id,))
        row = await cursor.fetchone()
        return int(row["channel_id"]) if row else None

    # ------------------------------------------------------------------
    # Custom Bot Wake-Word Nicknames (per-server or per-user DM)
    # ------------------------------------------------------------------

    async def set_bot_nickname(self, scope_key: str, nickname: str) -> None:
        await self.conn.execute(
            """
            INSERT INTO bot_nicknames (scope_key, nickname)
            VALUES (?, ?)
            ON CONFLICT(scope_key) DO UPDATE SET nickname = excluded.nickname
            """,
            (scope_key, nickname.strip()),
        )
        await self.conn.commit()

    async def clear_bot_nickname(self, scope_key: str) -> None:
        await self.conn.execute("DELETE FROM bot_nicknames WHERE scope_key = ?", (scope_key,))
        await self.conn.commit()

    async def get_bot_nickname(self, scope_key: str) -> str | None:
        cursor = await self.conn.execute("SELECT nickname FROM bot_nicknames WHERE scope_key = ?", (scope_key,))
        row = await cursor.fetchone()
        return str(row["nickname"]) if row else None

    # ------------------------------------------------------------------
    # Student Inbox (DM) Notice Subscriptions
    # ------------------------------------------------------------------

    async def set_dm_notice_subscription(self, discord_user_id: int, enabled: bool) -> None:
        await self.conn.execute(
            """
            INSERT INTO dm_notice_subscribers (discord_user_id, enabled, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(discord_user_id) DO UPDATE SET
                enabled = excluded.enabled,
                updated_at = excluded.updated_at
            """,
            (discord_user_id, 1 if enabled else 0, _utc_now_iso()),
        )
        await self.conn.commit()

    async def ensure_dm_notice_subscriber(self, discord_user_id: int) -> None:
        """Auto-enroll a DM user for AIUB notices unless they previously opted out."""
        await self.conn.execute(
            """
            INSERT OR IGNORE INTO dm_notice_subscribers (discord_user_id, enabled, updated_at)
            VALUES (?, 1, ?)
            """,
            (discord_user_id, _utc_now_iso()),
        )
        await self.conn.commit()

    async def get_dm_notice_subscribers(self) -> list[int]:
        cursor = await self.conn.execute(
            "SELECT discord_user_id FROM dm_notice_subscribers WHERE enabled = 1"
        )
        rows = await cursor.fetchall()
        return [int(r["discord_user_id"]) for r in rows]

    async def get_dm_notice_opt_outs(self) -> set[int]:
        cursor = await self.conn.execute(
            "SELECT discord_user_id FROM dm_notice_subscribers WHERE enabled = 0"
        )
        rows = await cursor.fetchall()
        return {int(r["discord_user_id"]) for r in rows}

    # ------------------------------------------------------------------
    # AIUB Official Website Knowledge Base
    # ------------------------------------------------------------------

    async def upsert_knowledge_page(self, url: str, title: str, section: str, content: str) -> None:
        await self.conn.execute(
            """
            INSERT INTO aiub_knowledge (url, title, section, content, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                title = excluded.title,
                section = excluded.section,
                content = excluded.content,
                updated_at = excluded.updated_at
            """,
            (url, title, section, content, _utc_now_iso()),
        )
        await self.conn.commit()

    async def get_knowledge_stats(self) -> tuple[int, str | None]:
        cursor = await self.conn.execute("SELECT COUNT(*) AS cnt, MAX(updated_at) AS latest FROM aiub_knowledge")
        row = await cursor.fetchone()
        return (int(row["cnt"]), row["latest"]) if row else (0, None)

    async def search_knowledge(self, query: str, limit: int = 4) -> list[dict[str, str]]:
        """Score and return top matching official AIUB knowledge pages for RAG context."""
        stopwords = {
            "the", "and", "for", "with", "from", "that", "this", "what", "how", "are", "was",
            "can", "you", "tell", "about", "does", "have", "into", "your", "our", "all", "any",
            "zoro", "please", "give", "know", "need", "want", "aiub",
        }
        allow_2 = {"fe", "cs", "se", "ba", "ma", "ee"}
        raw_tokens = [
            t.strip("?!.,:;()[]\"'").lower()
            for t in query.replace("/", " ").replace("-", " ").split()
        ]
        tokens = [
            t for t in raw_tokens
            if t and t not in stopwords and (len(t) >= 3 or t in allow_2)
        ]
        if not tokens:
            tokens = [t for t in raw_tokens if len(t) >= 2]
        if not tokens:
            return []

        cursor = await self.conn.execute("SELECT url, title, section, content FROM aiub_knowledge")
        rows = await cursor.fetchall()

        scored: list[tuple[int, dict[str, str]]] = []
        for r in rows:
            title_l = r["title"].lower()
            sec_l = r["section"].lower()
            content_l = r["content"].lower()
            score = 0
            for tok in tokens:
                if tok in title_l:
                    score += 6
                if tok in sec_l:
                    score += 4
                if tok in content_l:
                    score += 1
            if score > 0:
                scored.append(
                    (
                        score,
                        {
                            "url": r["url"],
                            "title": r["title"],
                            "section": r["section"],
                            "content": r["content"],
                        },
                    )
                )

        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:limit]]

    # ------------------------------------------------------------------
    # Private Zero-Knowledge AIUB ID Card Verification (Encrypted Blobs Only)
    # ------------------------------------------------------------------

    async def upsert_verification_submission(
        self,
        *,
        discord_user_id: int,
        discord_username: str,
        front_blob_path: str,
        back_blob_path: str,
        wrapped_key_b64: str,
        front_iv_b64: str,
        back_iv_b64: str,
        oauth_access_token: str | None,
        expires_at: str,
        target_guild_id: int | None = None,
    ) -> tuple[str | None, str | None]:
        """Store a pending encrypted submission; returns any previous blob paths so caller deletes them."""
        cur = await self.conn.execute(
            "SELECT front_blob_path, back_blob_path FROM verification_submissions WHERE discord_user_id = ?",
            (discord_user_id,),
        )
        old = await cur.fetchone()
        old_paths = (old["front_blob_path"], old["back_blob_path"]) if old else (None, None)

        enc_token = self._crypto.encrypt_text(oauth_access_token) if oauth_access_token else None
        await self.conn.execute(
            """
            INSERT INTO verification_submissions (
                discord_user_id, discord_username, status,
                front_blob_path, back_blob_path, wrapped_key_b64, front_iv_b64, back_iv_b64,
                oauth_access_token_enc, target_guild_id, note, submitted_at, expires_at, reviewed_at
            )
            VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL)
            ON CONFLICT(discord_user_id) DO UPDATE SET
                discord_username = excluded.discord_username,
                status = 'pending',
                front_blob_path = excluded.front_blob_path,
                back_blob_path = excluded.back_blob_path,
                wrapped_key_b64 = excluded.wrapped_key_b64,
                front_iv_b64 = excluded.front_iv_b64,
                back_iv_b64 = excluded.back_iv_b64,
                oauth_access_token_enc = COALESCE(excluded.oauth_access_token_enc, verification_submissions.oauth_access_token_enc),
                target_guild_id = COALESCE(excluded.target_guild_id, verification_submissions.target_guild_id),
                note = NULL,
                submitted_at = excluded.submitted_at,
                expires_at = excluded.expires_at,
                reviewed_at = NULL
            """,
            (
                discord_user_id,
                discord_username,
                front_blob_path,
                back_blob_path,
                wrapped_key_b64,
                front_iv_b64,
                back_iv_b64,
                enc_token,
                target_guild_id,
                _utc_now_iso(),
                expires_at,
            ),
        )
        await self.conn.commit()
        return old_paths

    async def get_verification_submission(self, discord_user_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM verification_submissions WHERE discord_user_id = ?",
            (discord_user_id,),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        item = dict(row)
        if item.get("oauth_access_token_enc"):
            try:
                item["oauth_access_token"] = self._crypto.decrypt_text(item["oauth_access_token_enc"])
            except Exception:
                item["oauth_access_token"] = None
        else:
            item["oauth_access_token"] = None
        return item

    async def list_pending_verifications(self) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT discord_user_id, discord_username, status, wrapped_key_b64, front_iv_b64, back_iv_b64,
                   submitted_at, expires_at
            FROM verification_submissions
            WHERE status = 'pending'
            ORDER BY submitted_at ASC
            """
        )
        return [dict(r) for r in await cur.fetchall()]

    async def finalize_verification_status(
        self,
        discord_user_id: int,
        new_status: str,
        note: str | None = None,
    ) -> tuple[str | None, str | None]:
        """Set final status (approved/rejected/resubmit_requested/withdrawn/expired) and wipe blob refs & OAuth token."""
        cur = await self.conn.execute(
            "SELECT front_blob_path, back_blob_path FROM verification_submissions WHERE discord_user_id = ?",
            (discord_user_id,),
        )
        row = await cur.fetchone()
        blob_paths = (row["front_blob_path"], row["back_blob_path"]) if row else (None, None)

        await self.conn.execute(
            """
            UPDATE verification_submissions
            SET status = ?,
                front_blob_path = NULL,
                back_blob_path = NULL,
                wrapped_key_b64 = NULL,
                front_iv_b64 = NULL,
                back_iv_b64 = NULL,
                oauth_access_token_enc = NULL,
                note = ?,
                reviewed_at = ?
            WHERE discord_user_id = ?
            """,
            (new_status, note, _utc_now_iso(), discord_user_id),
        )
        await self.conn.commit()
        return blob_paths

    async def expire_old_verifications(self, now_iso: str) -> list[tuple[int, str | None, str | None]]:
        """Mark pending submissions past expires_at as expired and return their blob paths for deletion."""
        cur = await self.conn.execute(
            """
            SELECT discord_user_id, front_blob_path, back_blob_path
            FROM verification_submissions
            WHERE status = 'pending' AND expires_at IS NOT NULL AND expires_at <= ?
            """,
            (now_iso,),
        )
        rows = await cur.fetchall()
        expired: list[tuple[int, str | None, str | None]] = []
        for r in rows:
            uid = int(r["discord_user_id"])
            paths = await self.finalize_verification_status(
                uid,
                "expired",
                note="Submission expired after 7 days. You may submit fresh photos anytime.",
            )
            expired.append((uid, paths[0], paths[1]))
        return expired

    async def is_user_verified_aiub(self, discord_user_id: int) -> bool:
        cur = await self.conn.execute(
            "SELECT status FROM verification_submissions WHERE discord_user_id = ?",
            (discord_user_id,),
        )
        row = await cur.fetchone()
        return bool(row and row["status"] == "approved")

    async def set_guild_verification_config(
        self,
        guild_id: int,
        verified_role_id: int | None,
        verify_channel_id: int | None,
        require_verified_role: bool = False,
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO guild_verification_config (guild_id, verified_role_id, verify_channel_id, require_verified_role)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                verified_role_id = excluded.verified_role_id,
                verify_channel_id = excluded.verify_channel_id,
                require_verified_role = excluded.require_verified_role
            """,
            (guild_id, verified_role_id, verify_channel_id, 1 if require_verified_role else 0),
        )
        await self.conn.commit()

    async def get_guild_verification_config(self, guild_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM guild_verification_config WHERE guild_id = ?",
            (guild_id,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def save_verification_otp(
        self,
        discord_user_id: int,
        email_hash: str,
        code_hash: str,
        expires_at: str,
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO verification_otps (discord_user_id, email_hash, code_hash, expires_at, attempts)
            VALUES (?, ?, ?, ?, 0)
            ON CONFLICT(discord_user_id) DO UPDATE SET
                email_hash = excluded.email_hash,
                code_hash = excluded.code_hash,
                expires_at = excluded.expires_at,
                attempts = 0
            """,
            (discord_user_id, email_hash, code_hash, expires_at),
        )
        await self.conn.commit()

    async def get_verification_otp(self, discord_user_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM verification_otps WHERE discord_user_id = ?",
            (discord_user_id,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def increment_verification_otp_attempts(self, discord_user_id: int) -> int:
        await self.conn.execute(
            "UPDATE verification_otps SET attempts = attempts + 1 WHERE discord_user_id = ?",
            (discord_user_id,),
        )
        await self.conn.commit()
        row = await self.get_verification_otp(discord_user_id)
        return int(row["attempts"]) if row else 0

    async def delete_verification_otp(self, discord_user_id: int) -> None:
        await self.conn.execute(
            "DELETE FROM verification_otps WHERE discord_user_id = ?",
            (discord_user_id,),
        )
        await self.conn.commit()

    async def mark_auto_verified(self, discord_user_id: int, discord_username: str, note: str) -> tuple[str | None, str | None]:
        """Record automatic verification approval and return any old encrypted blob paths for deletion."""
        cur = await self.conn.execute(
            "SELECT front_blob_path, back_blob_path FROM verification_submissions WHERE discord_user_id = ?",
            (discord_user_id,),
        )
        old = await cur.fetchone()
        old_paths = (old["front_blob_path"], old["back_blob_path"]) if old else (None, None)

        now = _utc_now_iso()
        await self.conn.execute(
            """
            INSERT INTO verification_submissions (
                discord_user_id, discord_username, status,
                front_blob_path, back_blob_path, wrapped_key_b64, front_iv_b64, back_iv_b64,
                oauth_access_token_enc, note, submitted_at, expires_at, reviewed_at
            )
            VALUES (?, ?, 'approved', NULL, NULL, NULL, NULL, NULL, NULL, ?, ?, NULL, ?)
            ON CONFLICT(discord_user_id) DO UPDATE SET
                discord_username = excluded.discord_username,
                status = 'approved',
                front_blob_path = NULL,
                back_blob_path = NULL,
                wrapped_key_b64 = NULL,
                front_iv_b64 = NULL,
                back_iv_b64 = NULL,
                oauth_access_token_enc = NULL,
                note = excluded.note,
                reviewed_at = excluded.reviewed_at
            """,
            (discord_user_id, discord_username, note, now, now),
        )
        await self.conn.commit()
        return old_paths

    # ------------------------------------------------------------------
    # Image Generation Daily Usage Limit (UTC, with rollback on failure)
    # ------------------------------------------------------------------

    async def check_and_increment_image_usage(
        self,
        discord_user_id: int,
        daily_limit: int,
    ) -> tuple[bool, int, int]:
        """Returns (allowed, used_after_or_current, daily_limit)."""
        today = _utc_today_iso()
        cursor = await self.conn.execute(
            "SELECT count FROM image_usage WHERE discord_user_id = ? AND usage_date = ?",
            (discord_user_id, today),
        )
        row = await cursor.fetchone()
        current = int(row["count"]) if row else 0
        if current >= daily_limit:
            return False, current, daily_limit

        new_count = current + 1
        await self.conn.execute(
            """
            INSERT INTO image_usage (discord_user_id, usage_date, count)
            VALUES (?, ?, ?)
            ON CONFLICT(discord_user_id, usage_date) DO UPDATE SET count = excluded.count
            """,
            (discord_user_id, today, new_count),
        )
        await self.conn.commit()
        return True, new_count, daily_limit

    async def decrement_image_usage(self, discord_user_id: int) -> None:
        """Roll back one image usage count when image generation fails."""
        today = _utc_today_iso()
        await self.conn.execute(
            """
            UPDATE image_usage
            SET count = CASE WHEN count > 0 THEN count - 1 ELSE 0 END
            WHERE discord_user_id = ? AND usage_date = ?
            """,
            (discord_user_id, today),
        )
        await self.conn.commit()

    # ------------------------------------------------------------------
    # Verified AIUB Memory & Temporary/Permanent Knowledge Cache
    # ------------------------------------------------------------------

    async def add_aiub_memory(
        self,
        topic: str,
        fact: str,
        *,
        scope: str,
        status: str,
        source_url: str | None = None,
        verification_note: str | None = None,
        submitted_by: int | None = None,
        submitted_by_name: str | None = None,
        verified_by: int | None = None,
        expires_at: str | None = None,
    ) -> int:
        now = _utc_now_iso()
        cursor = await self.conn.execute(
            """
            INSERT INTO bot_aiub_memory (
                topic, fact, scope, status, source_url, verification_note,
                submitted_by, submitted_by_name, verified_by, expires_at, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                topic.strip(),
                fact.strip(),
                scope,
                status,
                source_url.strip() if source_url else None,
                verification_note,
                submitted_by,
                submitted_by_name,
                verified_by,
                expires_at,
                now,
                now,
            ),
        )
        await self.conn.commit()
        return int(cursor.lastrowid)

    async def search_verified_memory(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """Search strictly verified, non-expired AIUB memory entries matching the query."""
        now = _utc_now_iso()
        cursor = await self.conn.execute(
            """
            SELECT id, topic, fact, scope, status, source_url, verification_note, expires_at, created_at, updated_at
            FROM bot_aiub_memory
            WHERE status = 'verified' AND (expires_at IS NULL OR expires_at > ?)
            """,
            (now,),
        )
        rows = [dict(r) for r in await cursor.fetchall()]
        if not rows:
            return []

        raw_tokens = [
            t.strip("?!.,:;()[]\"'").lower()
            for t in query.replace("/", " ").replace("-", " ").split()
        ]
        stopwords = {
            "the", "and", "for", "with", "from", "that", "this", "what", "how", "are", "was",
            "can", "you", "tell", "about", "does", "have", "into", "your", "our", "all", "any",
            "zoro", "please", "give", "know", "need", "want", "aiub",
        }
        tokens = [t for t in raw_tokens if t and t not in stopwords and len(t) >= 2]
        if not tokens:
            tokens = [t for t in raw_tokens if len(t) >= 2]
        if not tokens:
            return rows[:limit]

        scored: list[tuple[int, dict[str, Any]]] = []
        for r in rows:
            topic_l = (r["topic"] or "").lower()
            fact_l = (r["fact"] or "").lower()
            score = 0
            for tok in tokens:
                if tok in topic_l:
                    score += 6
                if tok in fact_l:
                    score += 2
            if score > 0:
                scored.append((score, r))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:limit]]

    async def list_aiub_memory(self, status: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        now = _utc_now_iso()
        if status:
            cursor = await self.conn.execute(
                """
                SELECT * FROM bot_aiub_memory
                WHERE status = ? AND (expires_at IS NULL OR expires_at > ?)
                ORDER BY id DESC LIMIT ?
                """,
                (status, now, limit),
            )
        else:
            cursor = await self.conn.execute(
                """
                SELECT * FROM bot_aiub_memory
                WHERE expires_at IS NULL OR expires_at > ?
                ORDER BY id DESC LIMIT ?
                """,
                (now, limit),
            )
        return [dict(r) for r in await cursor.fetchall()]

    async def update_aiub_memory_status(
        self,
        memory_id: int,
        status: str,
        verified_by: int | None,
        note: str,
    ) -> dict[str, Any] | None:
        now = _utc_now_iso()
        await self.conn.execute(
            """
            UPDATE bot_aiub_memory
            SET status = ?, verified_by = ?, verification_note = ?, updated_at = ?
            WHERE id = ?
            """,
            (status, verified_by, note, now, memory_id),
        )
        await self.conn.commit()
        cursor = await self.conn.execute("SELECT * FROM bot_aiub_memory WHERE id = ?", (memory_id,))
        row = await cursor.fetchone()
        return dict(row) if row else None

    async def delete_aiub_memory(self, memory_id: int) -> bool:
        cursor = await self.conn.execute("DELETE FROM bot_aiub_memory WHERE id = ?", (memory_id,))
        await self.conn.commit()
        return cursor.rowcount > 0

    async def purge_expired_memory(self) -> int:
        now = _utc_now_iso()
        cursor = await self.conn.execute(
            "DELETE FROM bot_aiub_memory WHERE expires_at IS NOT NULL AND expires_at <= ?",
            (now,),
        )
        await self.conn.commit()
        return cursor.rowcount


def _parse_id_tuple(student_id: str) -> tuple[int, int, int] | None:
    parts = student_id.strip().split("-")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    return int(parts[0]), int(parts[1]), int(parts[2])


def _id_in_range(student_id: str, start_id: str, end_id: str) -> bool:
    sid = _parse_id_tuple(student_id)
    start = _parse_id_tuple(start_id)
    end = _parse_id_tuple(end_id)
    if not (sid and start and end):
        return False
    lo, hi = (start, end) if start <= end else (end, start)
    return lo <= sid <= hi

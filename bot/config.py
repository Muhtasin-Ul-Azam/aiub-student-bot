"""Typed configuration loader for the AIUB Student Bot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _parse_int(raw: str | None, default: int, minimum: int = 1) -> int:
    cleaned = (raw or "").strip()
    if not cleaned:
        return default
    try:
        return max(minimum, int(cleaned))
    except ValueError:
        return default


def _parse_optional_int(raw: str | None) -> int | None:
    cleaned = (raw or "").strip()
    return int(cleaned) if cleaned.isdigit() else None


def _parse_str_tuple(raw: str) -> tuple[str, ...]:
    vals: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            vals.append(cleaned)
    return tuple(vals)


def _parse_int_set(raw: str) -> frozenset[int]:
    values: set[int] = set()
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned.isdigit():
            values.add(int(cleaned))
    return frozenset(values)


@dataclass(frozen=True)
class Settings:
    discord_token: str
    discord_guild_id: int | None
    owner_user_id: int | None
    gemini_api_key: str
    gemini_text_model: str
    gemini_image_model: str
    image_gen_daily_limit: int
    voice_tts_voice: str
    voice_idle_timeout_seconds: int
    encryption_key: str
    id_hash_secret: str
    admin_role_ids: frozenset[int]
    cr_role_ids: frozenset[int]
    aiub_notices_url: str
    aiub_portal_url: str
    notice_poll_interval_minutes: int
    verify_portal_enabled: bool
    verify_portal_host: str
    verify_portal_port: int
    verify_portal_base_url: str
    discord_client_id: str
    discord_client_secret: str
    verify_guild_id: int | None
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_pass: str
    smtp_from: str
    email_webhook_url: str
    email_webhook_secret: str
    database_path: Path
    log_level: str
    default_bot_nickname: str = "Zoro"
    gemini_backup_api_keys: tuple[str, ...] = ()
    llm_fallback_base_url: str = ""
    llm_fallback_api_key: str = ""
    llm_fallback_model: str = "llama-3.3-70b-versatile"

    @property
    def project_root(self) -> Path:
        return Path(__file__).resolve().parent.parent

    @property
    def applications_path(self) -> Path:
        return self.project_root / "data" / "aiub_applications.json"

    @property
    def verify_blob_dir(self) -> Path:
        return self.project_root / "tmp" / "verify_blobs"

    @property
    def creator_public_key_path(self) -> Path:
        return self.project_root / "data" / "creator_public_key.jwk"


def load_settings(env_file: str | Path | None = None) -> Settings:
    """Load settings from environment variables and optional .env file."""
    load_dotenv(dotenv_path=env_file)

    db_raw = os.getenv("DATABASE_PATH", "data/aiub_student_bot.db").strip() or "data/aiub_student_bot.db"
    db_path = Path(db_raw)
    if not db_path.is_absolute():
        db_path = Path(__file__).resolve().parent.parent / db_path

    return Settings(
        discord_token=os.getenv("DISCORD_TOKEN", "").strip(),
        discord_guild_id=_parse_optional_int(os.getenv("DISCORD_GUILD_ID")),
        owner_user_id=_parse_optional_int(os.getenv("OWNER_USER_ID")),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_text_model=os.getenv("GEMINI_TEXT_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite",
        gemini_image_model=os.getenv("GEMINI_IMAGE_MODEL", "gemini-3.1-flash-image").strip() or "gemini-3.1-flash-image",
        image_gen_daily_limit=_parse_int(os.getenv("IMAGE_GEN_DAILY_LIMIT"), default=3, minimum=1),
        voice_tts_voice=os.getenv("VOICE_TTS_VOICE", "en-US-AndrewNeural").strip() or "en-US-AndrewNeural",
        voice_idle_timeout_seconds=_parse_int(os.getenv("VOICE_IDLE_TIMEOUT_SECONDS"), default=300, minimum=30),
        encryption_key=os.getenv("ENCRYPTION_KEY", "").strip(),
        id_hash_secret=os.getenv("ID_HASH_SECRET", "change-me-in-production").strip() or "change-me-in-production",
        admin_role_ids=_parse_int_set(os.getenv("ADMIN_ROLE_IDS", "")),
        cr_role_ids=_parse_int_set(os.getenv("CR_ROLE_IDS", "")),
        aiub_notices_url=os.getenv("AIUB_NOTICES_URL", "https://www.aiub.edu/category/notices").strip()
        or "https://www.aiub.edu/category/notices",
        aiub_portal_url=os.getenv("AIUB_PORTAL_URL", "https://portal.aiub.edu").strip() or "https://portal.aiub.edu",
        notice_poll_interval_minutes=_parse_int(os.getenv("NOTICE_POLL_INTERVAL_MINUTES"), default=1, minimum=1),
        verify_portal_enabled=os.getenv("VERIFY_PORTAL_ENABLED", "true").strip().lower() in ("1", "true", "yes"),
        verify_portal_host=os.getenv("VERIFY_PORTAL_HOST", "0.0.0.0" if os.getenv("PORT") else "127.0.0.1").strip()
        or "127.0.0.1",
        verify_portal_port=_parse_int(os.getenv("PORT") or os.getenv("VERIFY_PORTAL_PORT"), default=8088, minimum=1),
        verify_portal_base_url=os.getenv("VERIFY_PORTAL_BASE_URL", "http://127.0.0.1:8088").strip().rstrip("/")
        or "http://127.0.0.1:8088",
        discord_client_id=os.getenv("DISCORD_CLIENT_ID", "").strip(),
        discord_client_secret=os.getenv("DISCORD_CLIENT_SECRET", "").strip(),
        verify_guild_id=_parse_optional_int(os.getenv("VERIFY_GUILD_ID")),
        smtp_host=os.getenv("SMTP_HOST", "").strip(),
        smtp_port=_parse_int(os.getenv("SMTP_PORT"), default=587, minimum=1),
        smtp_user=os.getenv("SMTP_USER", "").strip(),
        smtp_pass=os.getenv("SMTP_PASS", "").strip(),
        smtp_from=os.getenv("SMTP_FROM", "").strip(),
        email_webhook_url=os.getenv("EMAIL_WEBHOOK_URL", "").strip(),
        email_webhook_secret=os.getenv("EMAIL_WEBHOOK_SECRET", "").strip(),
        database_path=db_path,
        log_level=(os.getenv("LOG_LEVEL", "INFO").strip() or "INFO").upper(),
        default_bot_nickname=os.getenv("DEFAULT_BOT_NICKNAME", "Zoro").strip(),
        gemini_backup_api_keys=_parse_str_tuple(os.getenv("GEMINI_API_KEYS", "")),
        llm_fallback_base_url=os.getenv("LLM_FALLBACK_BASE_URL", "").strip().rstrip("/"),
        llm_fallback_api_key=os.getenv("LLM_FALLBACK_API_KEY", "").strip(),
        llm_fallback_model=os.getenv("LLM_FALLBACK_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile",
    )

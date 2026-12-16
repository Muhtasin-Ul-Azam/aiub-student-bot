"""Automatic creator/owner DM alerting whenever a student encounters a problem."""

from __future__ import annotations

import logging
import time
import traceback
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord

from bot.branding import apply_aiub_branding
from bot.services.privacy import AIUB_STUDENT_ID_RE

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)


def sanitize_error_text(text: str) -> str:
    """Redact any accidental AIUB student IDs before sending alert text to the creator."""
    return AIUB_STUDENT_ID_RE.sub("[REDACTED-ID]", text or "")


class OwnerNotifier:
    """Sends rate-limited, privacy-safe problem alerts to the bot creator via DM."""

    def __init__(self, bot: AIUBStudentBot, cooldown_seconds: int = 180) -> None:
        self.bot = bot
        self.cooldown_seconds = cooldown_seconds
        self._owner_id: int | None = bot.settings.owner_user_id
        self._last_sent: dict[str, float] = {}
        self._active_incidents: set[str] = set()

    def has_active_incident(self, source: str) -> bool:
        """Return True if a problem alert was previously sent for this source and not yet resolved."""
        return source in self._active_incidents

    async def resolve_owner(self) -> discord.User | None:
        """Resolve the creator Discord User from OWNER_USER_ID or Discord application info."""
        if self._owner_id is None:
            try:
                app_info = await self.bot.application_info()
                if app_info.team and app_info.team.owner_id:
                    self._owner_id = app_info.team.owner_id
                elif app_info.owner:
                    self._owner_id = app_info.owner.id
            except Exception:
                logger.warning("Could not resolve Discord application owner.")
                return None

        if self._owner_id is None:
            return None

        owner = self.bot.get_user(self._owner_id)
        if owner is not None:
            return owner
        try:
            return await self.bot.fetch_user(self._owner_id)
        except Exception:
            logger.warning("Could not fetch owner user %s", self._owner_id)
            return None

    async def notify_problem(
        self,
        *,
        source: str,
        summary: str,
        user: discord.abc.User | None = None,
        guild_name: str | None = None,
        channel_name: str | None = None,
        exc: BaseException | None = None,
        bypass_cooldown: bool = False,
    ) -> bool:
        """DM the bot creator about a runtime error or student bug report."""
        exc_type = type(exc).__name__ if exc is not None else "Report"
        dedupe_key = f"{source}:{exc_type}:{summary[:80]}"
        now = time.monotonic()

        if not bypass_cooldown:
            last = self._last_sent.get(dedupe_key, 0.0)
            if (now - last) < self.cooldown_seconds:
                return False
            self._last_sent[dedupe_key] = now
            # Bound cache size
            if len(self._last_sent) > 200:
                cutoff = now - self.cooldown_seconds
                self._last_sent = {k: v for k, v in self._last_sent.items() if v >= cutoff}

        owner = await self.resolve_owner()
        if owner is None:
            return False

        safe_summary = sanitize_error_text(summary)[:1000]
        embed = discord.Embed(
            title=f"Bot Alert — {source}"[:256],
            description=safe_summary,
            color=discord.Color.red() if exc is not None else discord.Color.orange(),
            timestamp=datetime.now(timezone.utc),
        )
        if user is not None:
            embed.add_field(name="Reported / Triggered By", value=f"{user} (`{user.id}`)", inline=True)
        location = guild_name or "Direct Message (DM)"
        if channel_name:
            location += f" / #{channel_name}"
        embed.add_field(name="Location", value=location[:256], inline=True)

        if exc is not None:
            tb_lines = traceback.format_exception(type(exc), exc, exc.__traceback__)
            tb_text = sanitize_error_text("".join(tb_lines))
            if len(tb_text) > 950:
                sliced = tb_text[-950:]
                nl = sliced.find("\n")
                tb_text = sliced[nl + 1 :] if nl != -1 else sliced
            embed.add_field(name=f"Error ({exc_type})", value=f"```py\n{tb_text}\n```", inline=False)

        apply_aiub_branding(embed, footer_text="AIUB Student Bot • Automatic Creator Problem Alert")

        try:
            await owner.send(embed=embed)
            self._active_incidents.add(source)
            return True
        except discord.HTTPException:
            logger.warning("Could not DM owner (%s) — DMs may be disabled.", owner.id)
            return False

    async def notify_resolved(
        self,
        *,
        source: str,
        summary: str,
        details: str | None = None,
        only_if_alerted: bool = True,
    ) -> bool:
        """DM the bot creator when a previously reported problem is resolved."""
        if only_if_alerted and source not in self._active_incidents:
            return False

        self._active_incidents.discard(source)
        # Clear cooldown keys for this source so future incidents alert immediately
        prefix = f"{source}:"
        self._last_sent = {k: v for k, v in self._last_sent.items() if not k.startswith(prefix)}

        owner = await self.resolve_owner()
        if owner is None:
            return False

        safe_summary = sanitize_error_text(summary)[:1000]
        embed = discord.Embed(
            title=f"Bot Resolved — {source}"[:256],
            description=safe_summary,
            color=discord.Color.green(),
            timestamp=datetime.now(timezone.utc),
        )
        if details:
            embed.add_field(name="Details", value=sanitize_error_text(details)[:1024], inline=False)

        apply_aiub_branding(embed, footer_text="AIUB Student Bot • Automatic Creator Recovery Alert")

        try:
            await owner.send(embed=embed)
            return True
        except discord.HTTPException:
            logger.warning("Could not DM owner (%s) for resolution alert — DMs may be disabled.", owner.id)
            return False

"""Private zero-knowledge AIUB ID card verification web portal (aiohttp).

Security guarantees:
- Front and back ID card photos are encrypted in the student's browser using the
  creator's RSA-OAEP public key + random AES-256-GCM key BEFORE upload.
- The server NEVER receives plaintext ID photos, student ID numbers, or OCR text.
- Encrypted blobs are stored only while pending review, deleted immediately upon
  Approve / Reject / Resubmit / Withdraw / replacement upload / 7-day expiry.
- Only the verified Discord account ID and verification status are retained.
"""

from __future__ import annotations

import base64
import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import aiohttp
import discord
from aiohttp import web

from bot.branding import AIUB_BLUE, apply_aiub_branding
from bot.services.email_sender import build_aiub_student_email

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)

_DISCORD_API = "https://discord.com/api/v10"
_MAX_ENCRYPTED_BLOB_BYTES = 12 * 1024 * 1024  # 12 MB per side
_SESSION_COOKIE = "aiub_verify_session"
_STATE_COOKIE = "aiub_oauth_state"


def delete_blob_files(*paths: str | None) -> None:
    """Safely delete encrypted temporary ID photo blobs from disk."""
    for raw in paths:
        if not raw:
            continue
        try:
            Path(raw).unlink(missing_ok=True)
        except Exception:
            logger.warning("Could not delete blob file (will retry on cleanup).")


def pick_general_chat_channel(guild: discord.Guild) -> discord.TextChannel | None:
    """Find a server's general chat channel (never #rules, #verify, staff, or notices) where the bot can send."""
    me = guild.me
    rules_ch_id = getattr(getattr(guild, "rules_channel", None), "id", None)
    blocked_keywords = ("verify", "rule", "moderator", "mod-only", "admin-only", "staff-only", "aiub-notice", "announcement")
    writable = [
        ch
        for ch in guild.text_channels
        if (rules_ch_id is None or getattr(ch, "id", None) != rules_ch_id)
        and not any(k in ch.name.lower() for k in blocked_keywords)
        and (me is None or ch.permissions_for(me).send_messages)
    ]
    if not writable:
        return None

    # 1. Exact 'general' match
    for ch in writable:
        if ch.name.lower() == "general":
            return ch
    # 2. Names starting with 'gen' (e.g., #gen-1, #general-chat) or containing 'general'
    for ch in writable:
        low = ch.name.lower()
        if low.startswith("gen") or "general" in low:
            return ch
    # 3. Discord's configured system channel
    if guild.system_channel in writable:
        return guild.system_channel
    # 4. #aiub-student-chat or first writable text channel
    for ch in writable:
        if ch.name.lower() == "aiub-student-chat":
            return ch
    return writable[0]


async def post_verified_student_introduction(guild: discord.Guild, user_id: int, username: str) -> bool:
    """Introduce a newly verified AIUB student in the server's general chat channel."""
    channel = pick_general_chat_channel(guild)
    if channel is None:
        return False
    embed = discord.Embed(
        title=f"🎓 Welcome to {guild.name}!",
        description=(
            f"Everyone say hi to <@{user_id}> (**{username}**) — officially verified as an **AIUB Student**! 🎉\n\n"
            "All server sections are now unlocked for you! Say **`Zoro`** anytime to chat, "
            "build your weekly timetable PNG with `/routine`, check live notices with `/notices`, or run `/help` to explore."
        ),
        color=AIUB_BLUE,
    )
    apply_aiub_branding(embed, footer_text="AIUB Student Bot (Zoro) • Verified AIUB Community", show_thumbnail=True)
    try:
        await channel.send(content=f"Welcome <@{user_id}>! 👋", embed=embed)
        return True
    except Exception:
        logger.warning("Could not post verified student intro in #%s (%s)", channel.name, guild.name)
        return False


class VerificationPortalServer:
    """Embedded aiohttp web server for private E2EE AIUB ID card verification."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot
        self._static_dir = Path(__file__).resolve().parent.parent / "verify_web"
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._signing_secret = bot.settings.id_hash_secret.encode("utf-8")
        # Short-lived in-memory OAuth & email caches keyed by discord_user_id (never logged, bounded to prevent leaks)
        self._oauth_tokens: dict[int, str] = {}
        self._pending_congrats_email: dict[int, str] = {}

    def _sign_session(self, payload: dict[str, Any]) -> str:
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        b64 = base64.urlsafe_b64encode(raw).decode("ascii")
        sig = hmac.new(self._signing_secret, b64.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{b64}.{sig}"

    def _read_session(self, request: web.Request) -> dict[str, Any] | None:
        cookie = request.cookies.get(_SESSION_COOKIE)
        if not cookie or "." not in cookie:
            return None
        b64, sig = cookie.rsplit(".", 1)
        expected = hmac.new(self._signing_secret, b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        try:
            data = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
            if data.get("exp", 0) < time.time():
                return None
            return data
        except Exception:
            return None

    async def _is_creator(self, user_id: int) -> bool:
        owner = await self.bot.owner_notifier.resolve_owner()
        return owner is not None and int(owner.id) == int(user_id)

    def _load_public_key_jwk(self) -> dict[str, Any] | None:
        path = self.bot.settings.creator_public_key_path
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def create_app(self) -> web.Application:
        app = web.Application(client_max_size=30 * 1024 * 1024)
        app.router.add_get("/", self.handle_verify_page)
        app.router.add_get("/health", self.handle_health)
        app.router.add_get("/verify", self.handle_verify_page)
        app.router.add_get("/review", self.handle_review_page)
        app.router.add_get("/manual", self.handle_user_manual)
        app.router.add_get("/favicon.ico", self.handle_favicon)
        app.router.add_get("/auth/login", self.handle_oauth_login)
        app.router.add_get("/auth/callback", self.handle_oauth_callback)
        app.router.add_post("/auth/logout", self.handle_logout)
        app.router.add_get("/api/me", self.handle_me)
        app.router.add_post("/api/submit", self.handle_submit)
        app.router.add_post("/api/withdraw", self.handle_withdraw)
        app.router.add_post("/api/auto-verify/request-code", self.handle_auto_verify_request_code)
        app.router.add_post("/api/auto-verify/confirm-code", self.handle_auto_verify_confirm_code)
        app.router.add_get("/api/creator/pending", self.handle_creator_pending)
        app.router.add_get("/api/creator/blob/{user_id}/{side}", self.handle_creator_blob)
        app.router.add_post("/api/creator/public-key", self.handle_creator_set_public_key)
        app.router.add_post("/api/creator/decide/{user_id}", self.handle_creator_decide)
        return app

    async def start(self) -> None:
        self.bot.settings.verify_blob_dir.mkdir(parents=True, exist_ok=True)
        app = self.create_app()
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(
            self._runner,
            host=self.bot.settings.verify_portal_host,
            port=self.bot.settings.verify_portal_port,
        )
        await self._site.start()
        self._keepalive_task: asyncio.Task[None] | None = None
        base_url = self.bot.settings.verify_portal_base_url
        if base_url.startswith("https://"):
            self._keepalive_task = asyncio.create_task(self._external_keepalive_loop(f"{base_url}/health"))
        logger.info(
            "Private AIUB Verification Portal listening on http://%s:%s (public URL: %s)",
            self.bot.settings.verify_portal_host,
            self.bot.settings.verify_portal_port,
            base_url,
        )

    async def _external_keepalive_loop(self, health_url: str) -> None:
        """Ping our own public HTTPS /health URL every 4 minutes so Render Free Tier stays awake 24/7."""
        timeout = aiohttp.ClientTimeout(total=15)
        while True:
            await asyncio.sleep(240)
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.get(health_url, headers={"User-Agent": "AIUB-KeepAlive/1.0"}) as resp:
                        logger.debug("Self keep-alive ping %s -> HTTP %s", health_url, resp.status)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Self keep-alive ping warning: %s", exc)

    async def stop(self) -> None:
        keepalive = getattr(self, "_keepalive_task", None)
        if keepalive is not None and not keepalive.done():
            keepalive.cancel()
            try:
                await keepalive
            except asyncio.CancelledError:
                pass
            self._keepalive_task = None
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
            self._site = None

    # ------------------------------------------------------------------
    # Static Pages
    # ------------------------------------------------------------------

    async def handle_health(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "bot": "AIUB Student Bot", "ready": self.bot.is_ready()})

    async def handle_verify_page(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(
            self._static_dir / "verify.html",
            headers={"Cache-Control": "public, max-age=300"},
        )

    async def handle_review_page(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(
            self._static_dir / "review.html",
            headers={"Cache-Control": "no-store"},
        )

    async def handle_favicon(self, request: web.Request) -> web.StreamResponse:
        logo = self.bot.settings.project_root / "assets" / "aiub_logo.png"
        if logo.exists():
            return web.FileResponse(
                logo,
                headers={"Content-Type": "image/png", "Cache-Control": "public, max-age=86400"},
            )
        return web.Response(status=204)

    async def handle_user_manual(self, request: web.Request) -> web.StreamResponse:
        manual = self.bot.settings.project_root / "docs" / "AIUB_Student_Bot_User_Manual.pdf"
        if manual.exists():
            return web.FileResponse(
                manual,
                headers={
                    "Content-Type": "application/pdf",
                    "Content-Disposition": 'inline; filename="AIUB_Student_Bot_User_Manual.pdf"',
                    "Cache-Control": "public, max-age=600",
                },
            )
        return web.Response(status=404, text="User Manual PDF not found.")

    # ------------------------------------------------------------------
    # Discord OAuth2 (identify + guilds.join)
    # ------------------------------------------------------------------

    async def handle_oauth_login(self, request: web.Request) -> web.StreamResponse:
        client_id = self.bot.settings.discord_client_id or (str(self.bot.user.id) if self.bot.user else "")
        if not client_id or not self.bot.settings.discord_client_secret:
            return web.Response(
                status=503,
                text="Discord OAuth2 is not configured yet. Set DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET in .env.",
            )

        next_path = request.query.get("next", "/verify")
        if next_path not in ("/verify", "/review"):
            next_path = "/verify"

        raw_gid = (request.query.get("guild_id") or "").strip()
        gid_part = raw_gid if raw_gid.isdigit() else ""

        state = secrets.token_urlsafe(24)
        redirect_uri = f"{self.bot.settings.verify_portal_base_url}/auth/callback"
        params = urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "identify guilds.join",
                "state": f"{state}:{next_path}:{gid_part}",
            }
        )
        resp = web.HTTPFound(f"https://discord.com/oauth2/authorize?{params}")
        resp.set_cookie(_STATE_COOKIE, state, httponly=True, samesite="Lax", max_age=600)
        return resp

    async def handle_oauth_callback(self, request: web.Request) -> web.StreamResponse:
        code = request.query.get("code")
        raw_state = request.query.get("state", "")
        expected_state = request.cookies.get(_STATE_COOKIE)

        if not code or ":" not in raw_state:
            return web.Response(status=400, text="Invalid OAuth2 callback.")
        parts = raw_state.split(":", 2)
        state_token = parts[0]
        next_path = parts[1] if len(parts) > 1 else "/verify"
        gid_str = parts[2] if len(parts) > 2 else ""
        target_guild_id = int(gid_str) if gid_str.isdigit() else None
        if not expected_state or not hmac.compare_digest(state_token, expected_state):
            return web.Response(status=400, text="OAuth2 state mismatch. Please try signing in again.")
        if next_path not in ("/verify", "/review"):
            next_path = "/verify"

        client_id = self.bot.settings.discord_client_id or (str(self.bot.user.id) if self.bot.user else "")
        redirect_uri = f"{self.bot.settings.verify_portal_base_url}/auth/callback"

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.post(
                f"{_DISCORD_API}/oauth2/token",
                data={
                    "client_id": client_id,
                    "client_secret": self.bot.settings.discord_client_secret,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            ) as token_resp:
                if token_resp.status != 200:
                    return web.Response(status=401, text="Discord OAuth2 token exchange failed.")
                token_data = await token_resp.json()

            access_token = token_data.get("access_token")
            if not access_token:
                return web.Response(status=401, text="Missing Discord access token.")

            async with session.get(
                f"{_DISCORD_API}/users/@me",
                headers={"Authorization": f"Bearer {access_token}"},
            ) as me_resp:
                if me_resp.status != 200:
                    return web.Response(status=401, text="Failed to fetch Discord profile.")
                me_data = await me_resp.json()

        user_id = int(me_data["id"])
        username = me_data.get("global_name") or me_data.get("username") or str(user_id)
        self._oauth_tokens[user_id] = access_token

        session_val = self._sign_session(
            {
                "uid": user_id,
                "username": username,
                "guild_id": target_guild_id,
                "exp": int(time.time()) + 86400,
            }
        )
        redirect_target = f"{next_path}?guild_id={target_guild_id}" if (next_path == "/verify" and target_guild_id) else next_path
        resp = web.HTTPFound(redirect_target)
        resp.del_cookie(_STATE_COOKIE)
        resp.set_cookie(
            _SESSION_COOKIE,
            session_val,
            httponly=True,
            samesite="Lax",
            secure=self.bot.settings.verify_portal_base_url.startswith("https://"),
            max_age=86400,
        )
        return resp

    async def handle_logout(self, request: web.Request) -> web.Response:
        resp = web.json_response({"ok": True})
        resp.del_cookie(_SESSION_COOKIE)
        return resp

    # ------------------------------------------------------------------
    # Student API
    # ------------------------------------------------------------------

    def _resolve_target_guild(self, guild_id: int | None) -> discord.Guild | None:
        if guild_id:
            g = self.bot.get_guild(int(guild_id))
            if g:
                return g
        if self.bot.settings.verify_guild_id:
            g = self.bot.get_guild(self.bot.settings.verify_guild_id)
            if g:
                return g
        return self.bot.guilds[0] if self.bot.guilds else None

    async def handle_me(self, request: web.Request) -> web.Response:
        sess = self._read_session(request)
        pub_jwk = self._load_public_key_jwk()
        q_gid = (request.query.get("guild_id") or "").strip()
        req_gid = int(q_gid) if q_gid.isdigit() else (sess.get("guild_id") if sess else None)
        target_guild = self._resolve_target_guild(req_gid)
        guild_name = target_guild.name if target_guild else "AIUB Student Discord Server"
        if sess is None:
            return web.json_response(
                {
                    "authenticated": False,
                    "public_key_configured": pub_jwk is not None,
                    "public_key_jwk": pub_jwk,
                    "smtp_configured": self.bot.email_sender.is_configured,
                    "target_guild_id": str(target_guild.id) if target_guild else None,
                    "target_guild_name": guild_name,
                }
            )

        uid = int(sess["uid"])
        sub = await self.bot.db.get_verification_submission(uid)
        return web.json_response(
            {
                "authenticated": True,
                "discord_user_id": str(uid),
                "username": sess["username"],
                "is_creator": await self._is_creator(uid),
                "public_key_configured": pub_jwk is not None,
                "public_key_jwk": pub_jwk,
                "smtp_configured": self.bot.email_sender.is_configured,
                "target_guild_id": str(target_guild.id) if target_guild else None,
                "target_guild_name": guild_name,
                "submission": {
                    "status": sub["status"],
                    "note": sub.get("note"),
                    "submitted_at": sub.get("submitted_at"),
                    "expires_at": sub.get("expires_at"),
                    "reviewed_at": sub.get("reviewed_at"),
                }
                if sub
                else None,
            }
        )

    async def handle_submit(self, request: web.Request) -> web.Response:
        sess = self._read_session(request)
        if sess is None:
            return web.json_response({"error": "Sign in with Discord first."}, status=401)
        if self._load_public_key_jwk() is None:
            return web.json_response(
                {"error": "Verification encryption key is not configured by the creator yet."},
                status=503,
            )

        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON payload."}, status=400)

        required = ("front_b64", "back_b64", "wrapped_key_b64", "front_iv_b64", "back_iv_b64")
        if any(not body.get(k) for k in required):
            return web.json_response({"error": "Both encrypted front and back ID photos are required."}, status=400)

        try:
            front_bytes = base64.b64decode(body["front_b64"], validate=True)
            back_bytes = base64.b64decode(body["back_b64"], validate=True)
        except Exception:
            return web.json_response({"error": "Malformed encrypted image payload."}, status=400)

        if not front_bytes or not back_bytes:
            return web.json_response({"error": "Encrypted photo payload cannot be empty."}, status=400)
        if len(front_bytes) > _MAX_ENCRYPTED_BLOB_BYTES or len(back_bytes) > _MAX_ENCRYPTED_BLOB_BYTES:
            return web.json_response({"error": "Encrypted photo exceeds maximum allowed size."}, status=413)

        uid = int(sess["uid"])
        blob_dir = self.bot.settings.verify_blob_dir
        blob_dir.mkdir(parents=True, exist_ok=True)
        nonce_tag = secrets.token_hex(8)
        front_path = blob_dir / f"{uid}_{nonce_tag}_front.enc"
        back_path = blob_dir / f"{uid}_{nonce_tag}_back.enc"

        front_path.write_bytes(front_bytes)
        back_path.write_bytes(back_bytes)

        expires_at = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%d %H:%M UTC")
        old_front, old_back = await self.bot.db.upsert_verification_submission(
            discord_user_id=uid,
            discord_username=sess["username"],
            front_blob_path=str(front_path),
            back_blob_path=str(back_path),
            wrapped_key_b64=str(body["wrapped_key_b64"]),
            front_iv_b64=str(body["front_iv_b64"]),
            back_iv_b64=str(body["back_iv_b64"]),
            oauth_access_token=self._oauth_tokens.get(uid),
            expires_at=expires_at,
            target_guild_id=sess.get("guild_id"),
        )
        # Immediately delete any replaced previous encrypted pair
        delete_blob_files(old_front, old_back)

        # Notify creator privately that a new encrypted verification is pending (zero PII/ID data)
        await self.bot.owner_notifier.notify_problem(
            source="New AIUB ID Verification Pending",
            summary=(
                f"A student (`{sess['username']}`, ID `{uid}`) submitted an end-to-end encrypted AIUB ID verification.\n"
                f"Review privately at: {self.bot.settings.verify_portal_base_url}/review"
            ),
            bypass_cooldown=True,
        )

        return web.json_response({"ok": True, "status": "pending", "expires_at": expires_at})

    async def handle_withdraw(self, request: web.Request) -> web.Response:
        sess = self._read_session(request)
        if sess is None:
            return web.json_response({"error": "Sign in with Discord first."}, status=401)
        uid = int(sess["uid"])
        old_front, old_back = await self.bot.db.finalize_verification_status(
            uid,
            "withdrawn",
            note="You withdrew your submission and both encrypted photos were deleted.",
        )
        delete_blob_files(old_front, old_back)
        self._oauth_tokens.pop(uid, None)
        return web.json_response({"ok": True, "status": "withdrawn"})

    # ------------------------------------------------------------------
    # 24/7 Automatic Verification via @student.aiub.edu OTP + Welcome Email
    # ------------------------------------------------------------------

    async def handle_auto_verify_request_code(self, request: web.Request) -> web.Response:
        sess = self._read_session(request)
        if sess is None:
            return web.json_response({"error": "Sign in with Discord first."}, status=401)
        if not self.bot.email_sender.is_configured:
            return web.json_response(
                {"error": "Automatic @student.aiub.edu email verification is not configured yet. Please submit for creator review below."},
                status=503,
            )

        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON."}, status=400)

        student_id = str(body.get("student_id") or "").strip()
        aiub_email = build_aiub_student_email(student_id)
        if not aiub_email:
            return web.json_response(
                {"error": "Invalid AIUB Student ID format. Expected XX-XXXXX-X (e.g., 26-65459-2)."},
                status=400,
            )

        uid = int(sess["uid"])
        code = f"{secrets.randbelow(1_000_000):06d}"
        email_hash = self.bot.crypto.hash_student_id(aiub_email)
        code_hash = hashlib.sha256(f"{uid}:{code}".encode("utf-8")).hexdigest()
        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M UTC")

        await self.bot.db.save_verification_otp(uid, email_hash, code_hash, expires_at)
        try:
            await self.bot.email_sender.send_verification_otp(aiub_email, code, sess["username"])
        except Exception:
            logger.exception("Failed to send @student.aiub.edu OTP email")
            return web.json_response(
                {"error": "Could not send verification email right now. Please try again or use creator review."},
                status=502,
            )

        # Keep email strictly in memory only for the congratulatory email upon confirmation (bounded to 500 entries)
        if len(self._pending_congrats_email) >= 500:
            self._pending_congrats_email.pop(next(iter(self._pending_congrats_email)))
        self._pending_congrats_email[uid] = aiub_email
        return web.json_response({"ok": True, "expires_at": expires_at})

    async def handle_auto_verify_confirm_code(self, request: web.Request) -> web.Response:
        sess = self._read_session(request)
        if sess is None:
            return web.json_response({"error": "Sign in with Discord first."}, status=401)
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON."}, status=400)

        code = str(body.get("code") or "").strip()
        if not code.isdigit() or len(code) != 6:
            return web.json_response({"error": "Enter the 6-digit verification code from your @student.aiub.edu inbox."}, status=400)

        uid = int(sess["uid"])
        otp = await self.bot.db.get_verification_otp(uid)
        if otp is None:
            return web.json_response({"error": "No active verification code found. Request a new code."}, status=400)

        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if otp["expires_at"] < now_iso:
            await self.bot.db.delete_verification_otp(uid)
            return web.json_response({"error": "Verification code expired. Please request a fresh code."}, status=400)

        if int(otp["attempts"]) >= 5:
            await self.bot.db.delete_verification_otp(uid)
            return web.json_response({"error": "Too many wrong attempts. Please request a new code."}, status=429)

        expected_hash = hashlib.sha256(f"{uid}:{code}".encode("utf-8")).hexdigest()
        if not hmac.compare_digest(expected_hash, otp["code_hash"]):
            attempts = await self.bot.db.increment_verification_otp_attempts(uid)
            return web.json_response({"error": f"Incorrect code ({attempts}/5 attempts)."}, status=400)

        # OTP verified! Delete OTP, admit student to ALL Discord servers, enroll in DM notices, notify creator DM, send Welcome email!
        await self.bot.db.delete_verification_otp(uid)
        await self.bot.db.ensure_dm_notice_subscriber(uid)
        target_gid = sess.get("guild_id")
        admit_note, unlocked_guilds = await self._admit_approved_student(
            uid,
            self._oauth_tokens.get(uid),
            target_guild_id=target_gid,
        )
        old_front, old_back = await self.bot.db.mark_auto_verified(uid, sess["username"], admit_note)
        delete_blob_files(old_front, old_back)
        self._oauth_tokens.pop(uid, None)

        # Immediately notify the creator's Discord inbox whenever ANY student verifies!
        await self._notify_creator_student_verified(
            user_id=uid,
            username=sess["username"],
            unlocked_guilds=unlocked_guilds,
            method="Automatic 24/7 @student.aiub.edu Verification",
        )

        # Send immediate transactional welcome email to @student.aiub.edu
        congrats_map = getattr(self, "_pending_congrats_email", {})
        aiub_email = congrats_map.pop(uid, None)
        if aiub_email and self.bot.email_sender.is_configured:
            tg = self._resolve_target_guild(target_gid)
            guild_name = tg.name if tg else "AIUB Student Discord Server"
            try:
                await self.bot.email_sender.send_congratulations_email(aiub_email, sess["username"], guild_name)
            except Exception:
                logger.warning("Verified student successfully, but welcome email failed to send.")

        return web.json_response({"ok": True, "status": "approved", "note": admit_note})

    # ------------------------------------------------------------------
    # Creator-Only Review API
    # ------------------------------------------------------------------

    async def _require_creator(self, request: web.Request) -> int | None:
        sess = self._read_session(request)
        if sess is None:
            return None
        uid = int(sess["uid"])
        return uid if await self._is_creator(uid) else None

    async def handle_creator_set_public_key(self, request: web.Request) -> web.Response:
        if await self._require_creator(request) is None:
            return web.json_response({"error": "Creator access required."}, status=403)
        try:
            body = await request.json()
            jwk = body.get("public_key_jwk")
            if not isinstance(jwk, dict) or jwk.get("kty") != "RSA" or "n" not in jwk or "e" not in jwk or "d" in jwk:
                return web.json_response(
                    {"error": "Provide a valid RSA PUBLIC key JWK only (never upload a private key!)."},
                    status=400,
                )
        except Exception:
            return web.json_response({"error": "Invalid JSON."}, status=400)

        path = self.bot.settings.creator_public_key_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(jwk, indent=2), encoding="utf-8")
        return web.json_response({"ok": True})

    async def handle_creator_pending(self, request: web.Request) -> web.Response:
        if await self._require_creator(request) is None:
            return web.json_response({"error": "Creator access required."}, status=403)
        rows = await self.bot.db.list_pending_verifications()
        for r in rows:
            r["discord_user_id"] = str(r["discord_user_id"])
        return web.json_response({"pending": rows})

    async def handle_creator_blob(self, request: web.Request) -> web.StreamResponse:
        if await self._require_creator(request) is None:
            return web.json_response({"error": "Creator access required."}, status=403)
        raw_uid = request.match_info["user_id"]
        side = request.match_info["side"]
        if not raw_uid.isdigit() or side not in ("front", "back"):
            return web.Response(status=400, text="Invalid parameters.")

        sub = await self.bot.db.get_verification_submission(int(raw_uid))
        if not sub or sub["status"] != "pending":
            return web.Response(status=404, text="Pending submission not found.")

        blob_path = sub.get("front_blob_path") if side == "front" else sub.get("back_blob_path")
        if not blob_path or not Path(blob_path).exists():
            return web.Response(status=404, text="Encrypted blob not found.")

        return web.Response(
            body=Path(blob_path).read_bytes(),
            content_type="application/octet-stream",
            headers={"Cache-Control": "no-store"},
        )

    async def handle_creator_decide(self, request: web.Request) -> web.Response:
        if await self._require_creator(request) is None:
            return web.json_response({"error": "Creator access required."}, status=403)
        raw_uid = request.match_info["user_id"]
        if not raw_uid.isdigit():
            return web.json_response({"error": "Invalid user_id."}, status=400)
        target_uid = int(raw_uid)

        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON."}, status=400)

        action = (body.get("action") or "").strip().lower()
        note = (body.get("note") or "").strip()[:300] or None
        if action not in ("approve", "reject", "resubmit"):
            return web.json_response({"error": "Action must be approve, reject, or resubmit."}, status=400)

        sub = await self.bot.db.get_verification_submission(target_uid)
        if sub is None:
            return web.json_response({"error": "Submission not found."}, status=404)

        admit_note = ""
        if action == "approve":
            admit_note, unlocked_guilds = await self._admit_approved_student(
                target_uid,
                sub.get("oauth_access_token"),
                target_guild_id=sub.get("target_guild_id"),
            )
            new_status = "approved"
            final_note = note or admit_note or "Approved! Welcome to the AIUB Student server."
            await self._notify_creator_student_verified(
                user_id=target_uid,
                username=sub.get("discord_username") or str(target_uid),
                unlocked_guilds=unlocked_guilds,
                method="Creator Manual Approval",
            )
        elif action == "resubmit":
            new_status = "resubmit_requested"
            final_note = note or "One or both ID photos were unclear/incomplete. Please retake and resubmit."
        else:
            new_status = "rejected"
            final_note = note or "Verification was not approved. Server access remains blocked."

        # Immediately delete both encrypted photo files & wipe OAuth token from DB
        old_front, old_back = await self.bot.db.finalize_verification_status(target_uid, new_status, note=final_note)
        delete_blob_files(old_front, old_back)
        self._oauth_tokens.pop(target_uid, None)

        return web.json_response({"ok": True, "status": new_status, "note": final_note})

    async def _notify_creator_student_verified(
        self,
        *,
        user_id: int,
        username: str,
        unlocked_guilds: list[str],
        method: str,
    ) -> None:
        """Send an instant DM notification to the bot creator's Discord inbox whenever a student gets verified."""
        try:
            owner = await self.bot.owner_notifier.resolve_owner()
            if owner is None:
                return
            now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            servers_text = ", ".join(f"**{g}**" for g in unlocked_guilds) if unlocked_guilds else "Recorded globally (ready for any server)"
            embed = discord.Embed(
                title="✅ New AIUB Student Verified!",
                description=(
                    f"• **Student:** {username} (<@{user_id}> | `{user_id}`)\n"
                    f"• **Method:** {method}\n"
                    f"• **Servers Unlocked:** {servers_text}\n"
                    f"• **Time:** `{now_utc}`"
                ),
                color=discord.Color.green(),
            )
            embed.set_footer(text="AIUB Student Bot • Automatic Verification Notification")
            await owner.send(embed=embed)
            logger.info("Sent verification DM notification to creator (%s) for student %s.", owner.id, user_id)

            # Also send a friendly verification confirmation DM to the student (if different from creator)
            if int(user_id) != int(owner.id):
                try:
                    student = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
                    if student is not None:
                        s_embed = discord.Embed(
                            title="🎉 You're Verified as an AIUB Student!",
                            description=(
                                f"Welcome **{username}**! Your AIUB student verification is complete.\n\n"
                                f"• **Unlocked Server(s):** {servers_text}\n"
                                "• You now have the **`Verified AIUB Student`** role and full access to all channels!\n"
                                "• Type `/help` anytime or just chat with me right here in DM."
                            ),
                            color=discord.Color.green(),
                        )
                        s_embed.set_footer(text="AIUB Student Bot (Zoro) • Automatic 24/7 Verification")
                        await student.send(embed=s_embed)
                except Exception:
                    logger.debug("Could not send welcome DM to student %s (DMs may be closed).", user_id)
        except Exception:
            logger.exception("Could not send creator verification DM notification for user %s", user_id)

    async def _admit_approved_student(
        self,
        user_id: int,
        oauth_access_token: str | None,
        *,
        target_guild_id: int | None = None,
    ) -> tuple[str, list[str]]:
        """Unlock Verified AIUB Student across EVERY connected server the student is in (and add to target server)."""
        target_guilds: list[discord.Guild] = list(self.bot.guilds)
        # Prioritize target_guild_id first if specified
        if target_guild_id:
            tg = self.bot.get_guild(int(target_guild_id))
            if tg and tg in target_guilds:
                target_guilds.remove(tg)
                target_guilds.insert(0, tg)

        unlocked_guilds: list[str] = []
        unlocked_guild_objs: list[discord.Guild] = []
        for guild in target_guilds:
            cfg = await self.bot.db.get_guild_verification_config(guild.id)
            role_id = cfg["verified_role_id"] if cfg else None
            role = guild.get_role(int(role_id)) if role_id else None
            if role is None:
                role = discord.utils.find(lambda r: r.name.lower() == "verified aiub student", guild.roles)
                role_id = role.id if role else None

            member = guild.get_member(user_id)
            if member is None:
                try:
                    member = await guild.fetch_member(user_id)
                except (discord.NotFound, discord.HTTPException):
                    member = None

            if member is not None:
                if role is not None:
                    try:
                        await member.add_roles(role, reason="AIUB Student Bot verification approved")
                        unlocked_guilds.append(guild.name)
                        unlocked_guild_objs.append(guild)
                    except Exception:
                        logger.warning("Could not assign verified role in guild %s", guild.name)
                continue

            # Not yet in server -> add them to the target server using their Discord OAuth2 guilds.join token
            is_primary_target = (target_guild_id and guild.id == int(target_guild_id)) or (
                not target_guild_id and self.bot.settings.verify_guild_id and guild.id == self.bot.settings.verify_guild_id
            )
            if oauth_access_token and is_primary_target:
                payload: dict[str, Any] = {"access_token": oauth_access_token}
                if role_id:
                    payload["roles"] = [str(role_id)]
                try:
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                        async with session.put(
                            f"{_DISCORD_API}/guilds/{guild.id}/members/{user_id}",
                            json=payload,
                            headers={"Authorization": f"Bot {self.bot.settings.discord_token}"},
                        ) as resp:
                            if resp.status in (201, 204):
                                unlocked_guilds.append(guild.name)
                                unlocked_guild_objs.append(guild)
                            else:
                                logger.warning("Discord guilds.join returned HTTP %s for guild %s", resp.status, guild.id)
                except Exception:
                    logger.warning("Failed to add approved student to guild %s", guild.id)

        # Introduce the newly verified student in each unlocked server's general chat!
        if unlocked_guild_objs:
            display_name = str(user_id)
            try:
                user_obj = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
                if user_obj is not None:
                    display_name = user_obj.display_name
            except Exception:
                pass
            for guild in unlocked_guild_objs:
                await post_verified_student_introduction(guild, user_id, display_name)

        if unlocked_guilds:
            return (
                f"Approved! Unlocked Verified AIUB Student access in {len(unlocked_guilds)} server(s): {', '.join(unlocked_guilds)}.",
                unlocked_guilds,
            )
        return ("Approved! Verification status recorded.", unlocked_guilds)

"""Async SMTP email sender for AIUB @student.aiub.edu OTP verification & welcome emails.

Formatted with RFC-5322 headers (Date, Message-ID, Reply-To) and clean
multipart text/plain + transactional text/html to maximize inbox deliverability
with Microsoft 365 / Outlook university mailboxes.
"""

from __future__ import annotations

import asyncio
import html
import logging
import smtplib
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

import aiohttp

from bot.services.privacy import normalize_student_id

logger = logging.getLogger(__name__)


def build_aiub_student_email(student_id: str) -> str | None:
    """Validate an AIUB student ID (XX-XXXXX-X) and return its official @student.aiub.edu address."""
    normalized = normalize_student_id(student_id)
    if not normalized:
        return None
    return f"{normalized}@student.aiub.edu"


class EmailSender:
    """Sends transactional verification OTPs and welcome emails strictly to @student.aiub.edu."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        from_addr: str,
        webhook_url: str = "",
        webhook_secret: str = "",
    ) -> None:
        self.host = host.strip()
        self.port = port
        self.user = user.strip()
        self.password = password.strip()
        self.from_addr = (from_addr or user).strip()
        self.webhook_url = webhook_url.strip()
        self.webhook_secret = webhook_secret.strip()

    @property
    def is_configured(self) -> bool:
        has_webhook = bool(self.webhook_url and self.webhook_secret)
        has_smtp = bool(self.host and self.user and self.password and self.from_addr)
        return has_webhook or has_smtp

    @property
    def _sender_domain(self) -> str:
        return self.from_addr.split("@", 1)[1] if "@" in self.from_addr else "localhost"

    @staticmethod
    def _assert_aiub_email(to_email: str) -> None:
        cleaned = to_email.strip().lower()
        if not cleaned.endswith("@student.aiub.edu"):
            raise ValueError("Verification emails can only be sent to official @student.aiub.edu addresses.")

    def _build_base_message(self, *, to_email: str, subject: str) -> EmailMessage:
        self._assert_aiub_email(to_email)
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = f"AIUB Student Verification <{self.from_addr}>"
        msg["To"] = to_email
        msg["Reply-To"] = self.from_addr
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=self._sender_domain)
        return msg

    async def _send_via_webhook(self, *, to_email: str, subject: str, text_body: str, html_body: str) -> None:
        """Deliver email over HTTPS port 443 (works on Render Free Tier where SMTP ports 25/465/587 are blocked)."""
        payload = {
            "secret": self.webhook_secret,
            "to": to_email,
            "subject": subject,
            "text": text_body,
            "html": html_body,
        }
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(self.webhook_url, json=payload, allow_redirects=True) as resp:
                body = await resp.text()
                if resp.status >= 400 or '"ok":false' in body.replace(" ", "").lower():
                    raise RuntimeError(f"Email HTTPS relay failed (HTTP {resp.status}): {body[:200]}")

    async def _send(self, msg: EmailMessage, *, text_body: str = "", html_body: str = "") -> None:
        if not self.is_configured:
            raise RuntimeError("Email delivery is not configured (set EMAIL_WEBHOOK_URL or SMTP_* in .env).")

        # Prefer HTTPS port-443 webhook when configured (never blocked by cloud firewalls)
        if self.webhook_url and self.webhook_secret:
            await self._send_via_webhook(
                to_email=str(msg["To"]),
                subject=str(msg["Subject"]),
                text_body=text_body,
                html_body=html_body,
            )
            return

        def _deliver() -> None:
            if self.port == 465:
                with smtplib.SMTP_SSL(self.host, self.port, timeout=15) as server:
                    server.login(self.user, self.password)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(self.host, self.port, timeout=15) as server:
                    server.ehlo()
                    server.starttls()
                    server.ehlo()
                    server.login(self.user, self.password)
                    server.send_message(msg)

        await asyncio.to_thread(_deliver)

    async def send_verification_otp(self, to_email: str, code: str, discord_username: str) -> None:
        """Send a transactional 6-digit verification code to the student's @student.aiub.edu inbox."""
        msg = self._build_base_message(
            to_email=to_email,
            subject=f"Your Discord verification code: {code}",
        )
        safe_user = html.escape(discord_username)
        safe_code = html.escape(code)

        text_body = (
            f"Hi {discord_username},\n\n"
            f"Your 6-digit verification code for the AIUB Student Discord server is: {code}\n\n"
            "Enter this code on the verification page within 15 minutes to complete verification.\n"
            "If you did not request this code, you can ignore this message.\n\n"
            "Regards,\n"
            "AIUB Student Discord Verification\n"
        )
        html_body = (
            f"""<!DOCTYPE html>
<html>
  <body style="font-family:Segoe UI,Arial,sans-serif;color:#1f2937;line-height:1.6;max-width:560px;margin:0 auto;padding:20px;">
    <p>Hi {safe_user},</p>
    <p>Your 6-digit verification code for the AIUB Student Discord server is:</p>
    <p style="font-size:24px;font-weight:700;letter-spacing:4px;background:#f3f4f6;padding:12px 18px;border-radius:8px;display:inline-block;margin:8px 0;">
      {safe_code}
    </p>
    <p style="font-size:14px;color:#4b5563;">Enter this code on the verification page within 15 minutes. If you did not request this code, you can ignore this message.</p>
    <p style="font-size:14px;color:#6b7280;">Regards,<br/>AIUB Student Discord Verification</p>
  </body>
</html>"""
        )
        msg.set_content(text_body)
        msg.add_alternative(html_body, subtype="html")
        await self._send(msg, text_body=text_body, html_body=html_body)
        logger.info("Sent transactional verification OTP email to an @student.aiub.edu address.")

    async def send_congratulations_email(
        self,
        to_email: str,
        discord_username: str,
        server_name: str = "AIUB Student Discord Server",
    ) -> None:
        """Send a clean transactional welcome confirmation email to the student's @student.aiub.edu inbox."""
        msg = self._build_base_message(
            to_email=to_email,
            subject=f"Verification confirmed for {server_name}",
        )
        safe_user = html.escape(discord_username)
        safe_server = html.escape(server_name)

        text_body = (
            f"Hi {discord_username},\n\n"
            f"Your AIUB student verification is confirmed and your Discord account now has the Verified AIUB Student role in {server_name}.\n\n"
            "You can type /help in the server to see available commands for AIUB notices, study tutoring, faculty email drafts, exam seats, and voice chat.\n\n"
            "For your privacy, no ID card photos or student ID numbers were kept after verification.\n\n"
            "Regards,\n"
            "AIUB Student Discord Verification\n"
        )
        html_body = (
            f"""<!DOCTYPE html>
<html>
  <body style="font-family:Segoe UI,Arial,sans-serif;color:#1f2937;line-height:1.6;max-width:560px;margin:0 auto;padding:20px;">
    <p>Hi {safe_user},</p>
    <p>Your AIUB student verification is confirmed, and your Discord account now has the <strong>Verified AIUB Student</strong> role in <strong>{safe_server}</strong>.</p>
    <p>Type <code>/help</code> in Discord to view available commands for official AIUB notices, study tutoring, faculty email drafts, exam seat lookup, and voice chat.</p>
    <p style="font-size:13px;color:#4b5563;">For your privacy, no ID card photos or student ID numbers were retained after verification.</p>
    <p style="font-size:14px;color:#6b7280;">Regards,<br/>AIUB Student Discord Verification</p>
  </body>
</html>"""
        )
        msg.set_content(text_body)
        msg.add_alternative(html_body, subtype="html")
        await self._send(msg, text_body=text_body, html_body=html_body)
        logger.info("Sent transactional welcome email to an @student.aiub.edu address.")

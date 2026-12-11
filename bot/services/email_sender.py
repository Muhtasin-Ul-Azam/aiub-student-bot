"""Async SMTP email sender for AIUB @student.aiub.edu OTP verification & congratulations emails."""

from __future__ import annotations

import asyncio
import logging
import smtplib
from email.message import EmailMessage

from bot.services.privacy import normalize_student_id

logger = logging.getLogger(__name__)


def build_aiub_student_email(student_id: str) -> str | None:
    """Validate an AIUB student ID (XX-XXXXX-X) and return its official @student.aiub.edu address."""
    normalized = normalize_student_id(student_id)
    if not normalized:
        return None
    return f"{normalized}@student.aiub.edu"


class EmailSender:
    """Sends verification OTPs and congratulations welcome emails strictly to @student.aiub.edu."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        from_addr: str,
    ) -> None:
        self.host = host.strip()
        self.port = port
        self.user = user.strip()
        self.password = password.strip()
        self.from_addr = (from_addr or user).strip()

    @property
    def is_configured(self) -> bool:
        return bool(self.host and self.user and self.password and self.from_addr)

    @staticmethod
    def _assert_aiub_email(to_email: str) -> None:
        cleaned = to_email.strip().lower()
        if not cleaned.endswith("@student.aiub.edu"):
            raise ValueError("Verification emails can only be sent to official @student.aiub.edu addresses.")

    async def _send(self, msg: EmailMessage) -> None:
        if not self.is_configured:
            raise RuntimeError("SMTP is not configured in .env (set SMTP_HOST, SMTP_USER, SMTP_PASS).")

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
        """Send a 6-digit one-time verification code to the student's @student.aiub.edu inbox."""
        self._assert_aiub_email(to_email)
        msg = EmailMessage()
        msg["Subject"] = "AIUB Student Discord — Your 6-Digit Verification Code"
        msg["From"] = f"AIUB Student Bot <{self.from_addr}>"
        msg["To"] = to_email
        msg.set_content(
            f"Hello {discord_username},\n\n"
            "You requested automatic verification to join the AIUB Student Discord server.\n\n"
            f"Your 6-digit verification code is:  {code}\n\n"
            "This code expires in 15 minutes. Enter it on the private verification page to unlock "
            "your Verified AIUB Student role immediately.\n\n"
            "If you did not request this code, you can safely ignore this email.\n\n"
            "— AIUB Student Bot (Zoro)\n"
        )
        await self._send(msg)
        logger.info("Sent verification OTP email to an @student.aiub.edu address.")

    async def send_congratulations_email(
        self,
        to_email: str,
        discord_username: str,
        server_name: str = "AIUB Student Discord Server",
    ) -> None:
        """Send a congratulatory welcome email to the student's @student.aiub.edu inbox once verified."""
        self._assert_aiub_email(to_email)
        msg = EmailMessage()
        msg["Subject"] = f"Congratulations! Welcome to {server_name}"
        msg["From"] = f"AIUB Student Bot <{self.from_addr}>"
        msg["To"] = to_email
        msg.set_content(
            f"Congratulations {discord_username}!\n\n"
            f"Your AIUB student account has been successfully verified, and you now have access to {server_name} "
            "with the Verified AIUB Student role!\n\n"
            "What you can do with AIUB Student Bot (Zoro) right away:\n"
            "• /notices — Get the latest official AIUB notices & attached PDFs\n"
            "• /ask & /tutor — Get step-by-step help across all AIUB faculties\n"
            "• /email — Draft professional emails to AIUB faculty\n"
            "• /seat — Privately check your exam seat assignments\n"
            "• /voice-join — Hang out and talk with Zoro in voice chat\n"
            "• /help — See all available commands\n\n"
            "For your privacy, no ID card photos or student ID numbers were retained.\n\n"
            "Welcome aboard!\n"
            "— AIUB Student Bot (Zoro)\n"
        )
        await self._send(msg)
        logger.info("Sent verification congratulations email to an @student.aiub.edu address.")

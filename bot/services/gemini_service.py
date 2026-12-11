"""Google Gemini AI service for CSE tutoring, casual humorous chat, voice audio, emails, and banners.

Enforces strict privacy guardrails before every API call so student IDs,
grades, personal schedules, and portal credentials never leave the local bot.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass

from google import genai
from google.genai import types

from bot.services.privacy import check_ai_prompt_privacy


class PrivacyViolationError(ValueError):
    """Raised when a user prompt contains personal academic data or credentials."""


@dataclass(frozen=True)
class EmailDraft:
    subject: str
    body: str


_BASE_PERSONALITY = (
    "You are the AIUB Student Bot — a warm, humorous, emotional, super student-friendly study buddy "
    "and senior-style companion for students across all faculties and departments at American International "
    "University-Bangladesh (AIUB) — including FST, FE, FBA, FASS, and FHLS. "
    "Personality rules:\n"
    "- Be genuinely expressive, witty, empathetic, and casual! Match the student's vibe — if they joke, tease, "
    "vent about late-night assignments, panic before midterms, or just want to hang out and chat, react like a real "
    "caring AIUB friend (with humor, relatable university jokes, and real encouragement).\n"
    "- Never sound robotic, stiff, or overly corporate. Stay respectful and supportive no matter how casually "
    "a student talks to you.\n"
    "- When explaining theory, math, programming, engineering, business, law, or science problems, stay 100% "
    "technically accurate and clear while keeping the tone lively and encouraging.\n"
    "- Privacy rule: Never ask students for their AIUB student ID, portal password, grades, or personal schedule."
)


_TEXT_FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.1-flash-lite")


class GeminiService:
    """Wrapper around the official google-genai SDK."""

    def __init__(self, api_key: str, text_model: str, image_model: str) -> None:
        if not api_key or api_key == "your_gemini_api_key_here":
            raise ValueError("GEMINI_API_KEY must be configured in .env before starting the bot.")
        self._client = genai.Client(api_key=api_key)
        self.text_model = text_model
        self.image_model = image_model

    def _generate_text_sync(self, contents: object, config: types.GenerateContentConfig) -> str:
        """Call generate_content with automatic fallback on 404/429/500/503 transient or model errors."""
        candidates = [self.text_model, *(m for m in _TEXT_FALLBACK_MODELS if m != self.text_model)]
        last_exc: Exception | None = None
        for model_id in candidates:
            try:
                resp = self._client.models.generate_content(
                    model=model_id,
                    contents=contents,
                    config=config,
                )
                return (resp.text or "").strip()
            except Exception as exc:
                last_exc = exc
                err_str = str(exc)
                if any(
                    tok in err_str
                    for tok in ("404", "NOT_FOUND", "429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "500", "INTERNAL")
                ):
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def _assert_safe_inputs(self, *texts: str) -> None:
        for text in texts:
            check = check_ai_prompt_privacy(text)
            if not check.allowed:
                raise PrivacyViolationError(check.reason or "Sensitive personal data detected.")

    async def ask_tutor(
        self,
        question: str,
        topic: str | None = None,
        step_by_step: bool = True,
        aiub_context: str = "",
    ) -> str:
        """Answer academic, analytical, programming, or AIUB questions with warm personality."""
        self._assert_safe_inputs(question, topic or "")

        system_instruction = _BASE_PERSONALITY + (
            "\nFor academic/analytical/programming questions, show clear step-by-step reasoning, key formulas, "
            "and time/space complexity where helpful, formatted cleanly for Discord markdown."
        )
        if not step_by_step:
            system_instruction += " Keep the reply punchy, conversational, and fun to read."
        if aiub_context:
            system_instruction += (
                "\n\nOFFICIAL AIUB WEBSITE & NOTICE KNOWLEDGE (use this authoritative info when answering AIUB questions):\n"
                + aiub_context
            )

        prompt = f"Topic: {topic}\n\nQuestion: {question}" if topic else question

        def _call() -> str:
            return self._generate_text_sync(
                prompt,
                types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=0.65 if not step_by_step else 0.45,
                    thinking_config=types.ThinkingConfig(
                        thinking_level="LOW" if step_by_step else "MINIMAL"
                    ),
                ),
            )

        text = await asyncio.to_thread(_call)
        return text or "Oof, my brain just hit a null pointer! Mind asking that one more time?"

    async def chat(
        self,
        message: str,
        *,
        history: list[tuple[str, str]] | None = None,
        for_voice: bool = False,
        user_name: str = "friend",
        aiub_context: str = "",
        bot_nickname: str = "",
    ) -> str:
        """Natural multi-turn casual/emotional chat for DM inbox, server channels, and voice chat."""
        self._assert_safe_inputs(message)

        system_instruction = _BASE_PERSONALITY + f"\nYou are currently chatting with a student named {user_name}."
        if bot_nickname:
            system_instruction += f"\nYour creator gave you the global nickname '{bot_nickname}', and students call you '{bot_nickname}' everywhere."
        if for_voice:
            system_instruction += (
                "\nVOICE MODE: Your reply will be spoken out loud in a Discord voice channel! "
                "Keep it expressive, lively, humorous, and natural to listen to (usually 2 to 5 sentences unless "
                "they ask for a detailed explanation). Do NOT use markdown symbols like **, ##, bullet lists, or code blocks."
            )
        else:
            system_instruction += " Keep formatting clean for Discord chat."
        if aiub_context:
            system_instruction += (
                "\n\nOFFICIAL AIUB WEBSITE & NOTICE KNOWLEDGE (use this authoritative info if relevant to what the student asked):\n"
                + aiub_context
            )

        contents: list[types.Content] = []
        for role, text in (history or [])[-12:]:
            # Re-verify history safety defensively
            if not check_ai_prompt_privacy(text).allowed:
                continue
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=message)]))

        def _call() -> str:
            cfg = types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=0.75,
                max_output_tokens=180 if for_voice else None,
                thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
            )
            return self._generate_text_sync(contents, cfg)

        text = await asyncio.to_thread(_call)
        return text or "Haha, my circuits froze for a second—say that again!"

    async def chat_from_audio(
        self,
        audio_bytes: bytes,
        mime_type: str,
        *,
        caption: str = "",
        history: list[tuple[str, str]] | None = None,
        for_voice: bool = True,
        user_name: str = "friend",
        bot_nickname: str = "",
    ) -> str:
        """Understand a student's voice message / audio clip and reply with humorous, empathetic persona."""
        if caption:
            self._assert_safe_inputs(caption)

        system_instruction = _BASE_PERSONALITY + (
            f"\nYou are listening to a voice message from a student named {user_name}. "
            "Respond directly to what they said (and their tone/emotion!). "
            "Never repeat or store any student ID or password if someone accidentally mentions one."
        )
        if bot_nickname:
            system_instruction += f"\nYour creator gave you the global nickname '{bot_nickname}', and students call you '{bot_nickname}' everywhere."
        if for_voice:
            system_instruction += (
                "\nVOICE MODE: Your reply will be spoken aloud in a Discord voice channel. "
                "Keep it warm, humorous, expressive, and concise (2 to 5 spoken sentences). "
                "Do NOT include markdown formatting like **, ##, or backticks."
            )

        contents: list[types.Content] = []
        for role, text in (history or [])[-8:]:
            if check_ai_prompt_privacy(text).allowed:
                contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))

        user_parts: list[types.Part] = [
            types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
            types.Part.from_text(
                text=caption.strip() or "Listen to this voice message from the student and reply naturally."
            ),
        ]
        contents.append(types.Content(role="user", parts=user_parts))

        def _call() -> str:
            cfg = types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=0.75,
                max_output_tokens=180 if for_voice else None,
                thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
            )
            return self._generate_text_sync(contents, cfg)

        text = await asyncio.to_thread(_call)
        return text or "I heard your voice clip, but my audio brain glitched—could you try that once more?"

    async def listen_in_vc(
        self,
        wav_bytes: bytes,
        *,
        user_name: str = "friend",
        bot_nickname: str = "Zoro",
        history: list[tuple[str, str]] | None = None,
        aiub_context: str = "",
    ) -> str | None:
        """Listen to a live VC microphone utterance. Returns spoken reply if addressed, or None if [IGNORE]."""
        nick = bot_nickname.strip() or "Zoro"
        system_instruction = (
            _BASE_PERSONALITY
            + f"\nYou are currently LIVE in a Discord voice channel listening to a student named {user_name}."
            + f"\nYour nickname is '{nick}' (students may also call you 'AIUB bot' or 'bot')."
            + "\nCRITICAL WAKE-WORD RULE:\n"
            + f"- Listen carefully to the audio. If the speaker is calling '{nick}' (or clearly speaking to you / asking you a question), "
            + "reply naturally, humorously, and expressively in 1 to 4 spoken sentences (NO markdown, NO **, NO bullet lists).\n"
            + "- If the audio is ONLY background noise, silence, coughing, or people talking to someone else without addressing you, "
            + "output ONLY the exact token: [IGNORE]"
        )
        if aiub_context:
            system_instruction += "\n\nOFFICIAL AIUB KNOWLEDGE:\n" + aiub_context

        contents: list[types.Content] = []
        for role, text in (history or [])[-6:]:
            if check_ai_prompt_privacy(text).allowed:
                contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))

        contents.append(
            types.Content(
                role="user",
                parts=[
                    types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                    types.Part.from_text(
                        text=f"Listen to {user_name}'s voice in Discord VC. Reply if they addressed '{nick}' or talked to you; otherwise output [IGNORE]."
                    ),
                ],
            )
        )

        def _call() -> str:
            return self._generate_text_sync(
                contents,
                types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=0.7,
                    max_output_tokens=160,
                    thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
                ),
            )

        raw = await asyncio.to_thread(_call)
        if not raw or "[IGNORE]" in raw.upper():
            return None
        return raw.strip()

    async def draft_faculty_email(
        self,
        faculty_name: str,
        course: str,
        purpose: str,
        details: str,
        tone: str = "Formal",
    ) -> EmailDraft:
        """Draft a polite, well-structured email to an AIUB faculty member."""
        self._assert_safe_inputs(faculty_name, course, purpose, details, tone)

        system_instruction = (
            "You help AIUB students draft professional, respectful emails to university faculty. "
            "Always use placeholders like [Your Full Name], [Your AIUB Student ID], and [Section] in the signature "
            "so the student fills in personal identifiers themselves before sending. "
            "Format the output strictly as:\n"
            "SUBJECT: <concise subject line>\n"
            "BODY:\n<email body>"
        )
        prompt = (
            f"Faculty Name/Title: {faculty_name}\n"
            f"Course: {course}\n"
            f"Purpose: {purpose}\n"
            f"Tone: {tone}\n"
            f"Context/Details: {details}\n"
        )

        def _call() -> str:
            return self._generate_text_sync(
                prompt,
                types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=0.3,
                ),
            )

        raw = await asyncio.to_thread(_call)
        subject = f"[{course}] {purpose}"
        body = raw
        if "SUBJECT:" in raw and "BODY:" in raw:
            after_subject = raw.split("SUBJECT:", 1)[1]
            subj_part, body_part = after_subject.split("BODY:", 1)
            subject = subj_part.strip() or subject
            body = body_part.strip() or body
        return EmailDraft(subject=subject, body=body)

    async def generate_banner(self, prompt: str, aspect_ratio: str = "16:9") -> bytes:
        """Generate a Discord banner or event graphic using the configured Gemini image model."""
        self._assert_safe_inputs(prompt)

        enhanced_prompt = (
            f"Clean, modern, high-resolution graphic design suitable for an AIUB student Discord server banner or event graphic. "
            f"Request: {prompt}"
        )

        def _call() -> bytes:
            model_lower = self.image_model.lower()
            if "imagen" in model_lower:
                result = self._client.models.generate_images(
                    model=self.image_model,
                    prompt=enhanced_prompt,
                    config=types.GenerateImagesConfig(
                        number_of_images=1,
                        aspect_ratio=aspect_ratio,
                        output_mime_type="image/png",
                    ),
                )
                if not result.generated_images:
                    raise RuntimeError("No image was returned by the image model.")
                img = result.generated_images[0].image
                if img.image_bytes:
                    return img.image_bytes
                raise RuntimeError("Image response did not contain binary bytes.")

            resp = self._client.models.generate_content(
                model=self.image_model,
                contents=enhanced_prompt,
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                ),
            )
            for candidate in resp.candidates or []:
                content = getattr(candidate, "content", None)
                for part in getattr(content, "parts", []) or []:
                    inline = getattr(part, "inline_data", None)
                    if inline and inline.data:
                        if isinstance(inline.data, bytes):
                            return inline.data
                        return base64.b64decode(inline.data)
            raise RuntimeError("No image bytes were returned by the configured Gemini image model.")

        return await asyncio.to_thread(_call)

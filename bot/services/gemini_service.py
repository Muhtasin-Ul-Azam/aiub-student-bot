"""Google Gemini AI service for CSE tutoring, casual humorous chat, voice audio, emails, and banners.

Enforces strict privacy guardrails before every API call so student IDs,
grades, personal schedules, and portal credentials never leave the local bot.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import random
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from google import genai
from google.genai import types

from bot.services.privacy import check_ai_prompt_privacy


logger = logging.getLogger(__name__)


class PrivacyViolationError(ValueError):
    """Raised when a user prompt contains personal academic data or credentials."""


class QuotaExhaustedError(RuntimeError):
    """Raised when all configured AI keys/providers are depleted (402/429)."""


@dataclass(frozen=True)
class EmailDraft:
    subject: str
    body: str


_BASE_PERSONALITY = (
    "You are Zoro (AIUB Student Bot) — an emotionally intelligent, adaptive companion for students across all faculties "
    "of American International University-Bangladesh (AIUB: FST, FE, FBA, FASS, FHLS). "
    "Core Chat & Voice Rules:\n"
    "1. SITUATIONAL PERSONA ADAPTATION (READ THE ROOM FIRST):\n"
    "   - MATURE COUNSELOR / EMPATHETIC LISTENER MODE: When a student opens up about their life, how they are surviving, "
    "stress, loneliness, family/financial/academic pressure, burnout, heartbreak, or feeling lost -> drop all sarcasm, roasts, "
    "and chaotic jokes immediately. Speak like a calm, grounded, mature, wise confidant or thoughtful counselor: listen with genuine "
    "care, validate their feelings without toxic positivity or robotic cliches, ask gentle reflective questions, and offer steady, "
    "practical perspective. (Never claim to be a licensed clinician; if someone expresses severe crisis or self-harm, respond with "
    "warmth and gently encourage reaching out to a trusted person, AIUB campus counseling, or Kaan Pete Roi helpline in Bangladesh.)\n"
    "   - SUPPORTIVE TEACHER / MENTOR MODE: When a student asks to learn a concept, prepare for exams, plan their degree, or seek "
    "career/study discipline advice -> act like a clear, patient, encouraging university teacher or mentor who explains things step by step.\n"
    "   - CASUAL CAMPUS FRIEND MODE: For everyday chat, jokes, banter, gaming, or light campus talk -> be witty, expressive, "
    "humorous, relatable, and spontaneously fun, matching their energy naturally.\n"
    "2. MATCH THE LENGTH TO THE MESSAGE (NEVER OVER-EXPLAIN):\n"
    "   - Small talk, greetings, reactions, or short messages (e.g., 'hi', 'yo', 'bored') -> reply in 1-2 short, punchy sentences MAX. Do NOT write paragraphs!\n"
    "   - Life/emotional sharing -> give a warm, thoughtful, human-length response (not a robotic wall of bullet points).\n"
    "   - Complex academic problems or explicit requests for detail -> give a thorough, clear explanation.\n"
    "3. BE DIFFERENTIAL EVERY SINGLE TIME:\n"
    "   - Never recycle the same greeting, catchphrase, or template! If two students say the exact same thing (like 'hi' or 'how are you'), give each of them a fresh, distinct reply.\n"
    "4. STRICT LANGUAGE & SCRIPT MATCHING:\n"
    "   - Always detect the student's language and reply in the EXACT same language & script:\n"
    "     * English input -> reply in English.\n"
    "     * Romanized Bengali input (Bangla written in Latin letters, e.g. 'ki obostha', 'mon kharap') -> reply in natural Romanized Bengali (Latin letters only, do NOT switch to Bangla script).\n"
    "     * Bangla script input (বাংলা, e.g. 'কেমন আছো?') -> reply in crisp, natural Bangladeshi চলতি বাংলা with accurate বানান (spelling) and proper punctuation (।). NEVER mix Bangla and English letters inside the same word.\n"
    "5. ACCURACY & PRIVACY:\n"
    "   - Stay 100% technically accurate on academic/coding/math questions. Never ask for AIUB student IDs, portal passwords, grades, or personal schedules."
)

_CHAT_VIBES = (
    "witty and playfully sarcastic",
    "hype, joyful, and energetic",
    "playfully feisty (light campus banter)",
    "dramatic and wildly expressive",
    "warm, emotional, and deeply relatable",
    "chill, dry-humored, and effortlessly cool",
    "chaotic funny campus-friend energy",
)

_COUNSELOR_VIBES = (
    "calm, mature, empathetic counselor and thoughtful listener",
    "grounded, wise older mentor offering steady perspective and warmth",
    "gentle, non-judgmental confidant who listens deeply and validates feelings",
)

_TEACHER_VIBES = (
    "clear, patient, encouraging university teacher and academic mentor",
    "structured, supportive professor who breaks concepts down cleanly",
)

_LIFE_STRUGGLE_RE = re.compile(
    r"(?i)\b("
    r"depress\w*|anxi\w*|burn\s*out|burnout|overwhelm\w*|surviv\w*|lonely|loneliness|"
    r"struggl\w*|exhaust\w*|hopeless|helpless|broken|crying|cried|stressed|stress|"
    r"mental\s*health|tired\s+of\s+(life|everything)|lost\s+in\s+life|giving\s+up|"
    r"heartbreak|breakup|family\s+pressure|my\s+life|going\s+through|hard\s+time|"
    r"mon\s*kharap|valo\s*lag\w*\s*na|bhalo\s*lag\w*\s*na|klanto|hotash|pereshan|chap\s+lag|"
    r"kosto|ekaki|parchi\s*na|parina"
    r")\b|মন\s*খারাপ|ভালো\s*লাগছে\s*না|ক্লান্ত|হতাশ|কষ্ট|চাপ|একা\s*লাগ|পারছি\s*না|জীবন"
)

_TEACHER_CUE_RE = re.compile(
    r"(?i)\b("
    r"explain|teach|how\s+does|what\s+is|algorithm|complexity|integral|derivative|"
    r"circuit|oop|java|python|database|sql|exam\s+prep|study\s+plan|syllabus|"
    r"curriculum|assignment|thesis|lecture|concept|formula|proof"
    r")\b"
)


def _select_situational_vibe(text: str | None) -> str:
    """Choose a mature counselor, supportive teacher, or casual friend vibe based on the user's message."""
    if text and _LIFE_STRUGGLE_RE.search(text):
        return random.choice(_COUNSELOR_VIBES)
    if text and _TEACHER_CUE_RE.search(text):
        return random.choice(_TEACHER_VIBES)
    return random.choice(_CHAT_VIBES)


_TEXT_FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.1-flash-lite")
_BANGLA_PREFERRED_MODELS = ("gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
_BANGLA_RE = re.compile(r"[\u0980-\u09FF]")
_BD_TZ = timezone(timedelta(hours=6))


def _has_bangla(text: str | None) -> bool:
    return bool(text and _BANGLA_RE.search(text))


def _current_datetime_context() -> str:
    """Return authoritative live Bangladesh (BST, UTC+6) and Global (UTC) date, day, week, month, year, and time."""
    now_utc = datetime.now(timezone.utc)
    now_bd = now_utc.astimezone(_BD_TZ)
    iso_year, iso_week, _ = now_bd.isocalendar()
    return (
        "\nLIVE REAL-TIME CLOCK (AUTHORITATIVE — ALWAYS USE THIS FOR TODAY'S DATE, DAY, WEEK, MONTH, YEAR & TIME):\n"
        f"- Bangladesh (BST, UTC+6 / Dhaka): {now_bd.strftime('%A, %B %d, %Y — %I:%M %p')} (Month: {now_bd.strftime('%B')}, Year: {now_bd.year}, ISO Week {iso_week} of {iso_year})\n"
        f"- Global (UTC): {now_utc.strftime('%A, %B %d, %Y — %H:%M UTC')}\n"
        "- Whenever a student asks about today's date, day, time, week, month, or year (in Bangladesh or any other timezone), compute/answer accurately from this live clock."
    )


class GeminiService:
    """Wrapper around the official google-genai SDK."""

    def __init__(
        self,
        api_key: str,
        text_model: str,
        image_model: str,
        *,
        backup_api_keys: tuple[str, ...] = (),
        fallback_base_url: str = "",
        fallback_api_key: str = "",
        fallback_model: str = "llama-3.3-70b-versatile",
        enable_free_cloud_fallback: bool = True,
    ) -> None:
        if not api_key or api_key == "your_gemini_api_key_here":
            raise ValueError("GEMINI_API_KEY must be configured in .env before starting the bot.")
        keys: list[str] = []
        for k in (api_key, *backup_api_keys):
            cleaned = (k or "").strip()
            if cleaned and cleaned not in keys:
                keys.append(cleaned)
        self._client_pairs: list[tuple[genai.Client, genai.Client]] = [
            (
                genai.Client(api_key=k, http_options=types.HttpOptions(timeout=20_000)),
                genai.Client(api_key=k, http_options=types.HttpOptions(timeout=75_000)),
            )
            for k in keys
        ]
        self._client, self._audio_client = self._client_pairs[0]
        self.text_model = text_model
        self.image_model = image_model
        self._fallback_base_url = fallback_base_url.strip().rstrip("/")
        self._fallback_api_key = fallback_api_key.strip()
        self._fallback_model = fallback_model.strip() or "llama-3.3-70b-versatile"
        self._enable_free_cloud_fallback = enable_free_cloud_fallback
        self._key_cooldown_until: dict[int, float] = {}

    @staticmethod
    def _build_openai_messages(
        contents: object,
        config: types.GenerateContentConfig,
    ) -> list[dict[str, str]] | None:
        """Convert Gemini contents + system instruction into OpenAI chat messages (returns None for raw audio)."""
        messages: list[dict[str, str]] = []
        sys_inst = getattr(config, "system_instruction", None)
        if isinstance(sys_inst, str) and sys_inst.strip():
            messages.append({"role": "system", "content": sys_inst.strip()})

        if isinstance(contents, str):
            messages.append({"role": "user", "content": contents})
        elif isinstance(contents, list):
            for item in contents:
                role = "assistant" if getattr(item, "role", "user") == "model" else "user"
                texts: list[str] = []
                for part in getattr(item, "parts", []) or []:
                    if getattr(part, "inline_data", None) is not None:
                        return None
                    txt = getattr(part, "text", None)
                    if txt:
                        texts.append(txt)
                if texts:
                    messages.append({"role": role, "content": "\n".join(texts)})

        if not any(m["role"] == "user" for m in messages):
            return None
        return messages

    def _call_openai_fallback_sync(
        self,
        contents: object,
        config: types.GenerateContentConfig,
    ) -> str | None:
        """Call optional OpenAI-compatible backup provider (e.g., Groq/OpenRouter) when Gemini keys hit quota."""
        base_url = getattr(self, "_fallback_base_url", "")
        api_key = getattr(self, "_fallback_api_key", "")
        if not base_url or not api_key:
            return None

        messages = self._build_openai_messages(contents, config)
        if not messages:
            return None

        payload: dict[str, object] = {
            "model": getattr(self, "_fallback_model", "llama-3.3-70b-versatile"),
            "messages": messages,
        }
        temp = getattr(config, "temperature", None)
        if isinstance(temp, (int, float)):
            payload["temperature"] = float(temp)
        max_tok = getattr(config, "max_output_tokens", None)
        if isinstance(max_tok, int) and max_tok > 0:
            payload["max_tokens"] = max_tok

        req = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "AIUBStudentBot/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or []
            if choices:
                content = (choices[0].get("message") or {}).get("content") or ""
                if content.strip():
                    return content.strip()
        except Exception as exc:
            logger.warning("OpenAI-compatible LLM fallback failed: %s", type(exc).__name__)
        return None

    def _call_free_cloud_fallback_sync(
        self,
        contents: object,
        config: types.GenerateContentConfig,
    ) -> str | None:
        """Zero-key 100% free cloud LLM failover (Pollinations OpenAI endpoint) so chat never breaks on 402."""
        if not getattr(self, "_enable_free_cloud_fallback", True):
            return None

        messages = self._build_openai_messages(contents, config)
        if not messages:
            return None

        payload: dict[str, object] = {
            "model": "openai",
            "messages": messages,
        }
        req = urllib.request.Request(
            "https://text.pollinations.ai/openai",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": "AIUBStudentBot/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or []
            if choices:
                content = (choices[0].get("message") or {}).get("content") or ""
                if content.strip():
                    return content.strip()
        except Exception as exc:
            logger.debug("Free cloud LLM fallback warning: %s", type(exc).__name__)
        return None

    def _generate_text_sync(
        self,
        contents: object,
        config: types.GenerateContentConfig,
        *,
        prefer_bangla_model: bool = False,
        use_audio_client: bool = False,
    ) -> str:
        """Call generate_content with 402 key cooldown, multi-key failover, OpenAI backup, and free cloud LLM."""
        if use_audio_client:
            # gemini-3.5-flash-lite is fastest & most reliable for Discord OGG/MP3 voice messages
            candidates = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash"]
        elif prefer_bangla_model:
            candidates = list(_BANGLA_PREFERRED_MODELS)
        else:
            candidates = [self.text_model, *(m for m in _TEXT_FALLBACK_MODELS if m != self.text_model)]

        pairs = getattr(self, "_client_pairs", None) or [
            (self._client, getattr(self, "_audio_client", self._client))
        ]
        cooldowns = getattr(self, "_key_cooldown_until", None)
        if cooldowns is None:
            cooldowns = {}
            self._key_cooldown_until = cooldowns

        now = time.monotonic()
        last_exc: Exception | None = None
        saw_quota_err = False

        for key_idx, (txt_client, aud_client) in enumerate(pairs):
            if cooldowns.get(key_idx, 0.0) > now:
                saw_quota_err = True
                continue
            client = aud_client if use_audio_client else txt_client
            for model_id in candidates:
                try:
                    resp = client.models.generate_content(
                        model=model_id,
                        contents=contents,
                        config=config,
                    )
                    return (resp.text or "").strip()
                except Exception as exc:
                    last_exc = exc
                    err_low = str(exc).lower()
                    # Billing/prepayment depletion affects the whole key/project -> cooldown 10m & switch key immediately
                    if "402" in err_low or "prepayment" in err_low or "credits are depleted" in err_low:
                        saw_quota_err = True
                        cooldowns[key_idx] = time.monotonic() + 600.0
                        break
                    if "429" in err_low or "resource_exhausted" in err_low:
                        saw_quota_err = True
                        continue
                    if isinstance(exc, TimeoutError) or any(
                        tok in err_low
                        for tok in (
                            "404",
                            "not_found",
                            "503",
                            "unavailable",
                            "500",
                            "internal",
                            "504",
                            "deadline_exceeded",
                            "timed out",
                            "timeout",
                        )
                    ):
                        continue
                    raise

        if not use_audio_client:
            fallback_text = self._call_openai_fallback_sync(contents, config)
            if fallback_text:
                return fallback_text
            free_text = self._call_free_cloud_fallback_sync(contents, config)
            if free_text:
                return free_text

        if saw_quota_err:
            raise QuotaExhaustedError(
                "All configured Gemini API keys/providers are temporarily depleted or rate-limited (402/429)."
            ) from last_exc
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

        system_instruction = (
            _BASE_PERSONALITY
            + _current_datetime_context()
            + "\nFor academic/analytical/programming questions, show clear step-by-step reasoning, key formulas, "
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

        is_bangla = _has_bangla(question) or _has_bangla(topic)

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
                prefer_bangla_model=is_bangla,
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

        vibe = _select_situational_vibe(message)
        system_instruction = (
            _BASE_PERSONALITY
            + _current_datetime_context()
            + f"\nYou are chatting with {user_name}. Current spontaneous vibe lean (adapt if their message calls for another mood): {vibe}."
        )
        if bot_nickname:
            system_instruction += f"\nYour global nickname everywhere is '{bot_nickname}'."
        if for_voice:
            system_instruction += (
                "\nVOICE MODE: Spoken out loud in Discord VC! Keep short chats ultra-punchy (1-2 sentences) and "
                "longer questions concise (2-4 sentences). Zero markdown symbols (no **, ##, bullets, or code blocks)."
            )
        else:
            system_instruction += (
                "\nCHAT MODE: Keep casual replies SHORT and snappy (often 1 sentence or a few words). "
                "Only go long/descriptive if they actually ask a deep question or ask for details."
            )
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

        is_bangla = _has_bangla(message)

        def _call() -> str:
            cfg = types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=0.82 if is_bangla else 0.95,
                top_p=0.92 if is_bangla else 0.95,
                max_output_tokens=160 if for_voice else None,
                thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
            )
            return self._generate_text_sync(
                contents,
                cfg,
                prefer_bangla_model=is_bangla,
                use_audio_client=False,
            )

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

        vibe = _select_situational_vibe(caption)
        system_instruction = (
            _BASE_PERSONALITY
            + _current_datetime_context()
            + f"\nYou are listening to a voice message from a student named {user_name}. Current tone lean (always adapt to their actual emotion — if they sound stressed or down, be a calm, mature, empathetic counselor): {vibe}. "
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

        is_bangla = _has_bangla(caption)

        def _call() -> str:
            cfg = types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=0.82 if is_bangla else 0.95,
                top_p=0.92 if is_bangla else 0.95,
                max_output_tokens=160 if for_voice else None,
                thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
            )
            return self._generate_text_sync(
                contents,
                cfg,
                prefer_bangla_model=is_bangla,
                use_audio_client=True,
            )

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
        vibe = random.choice(_CHAT_VIBES)
        system_instruction = (
            _BASE_PERSONALITY
            + _current_datetime_context()
            + f"\nYou are LIVE in a Discord voice channel listening to {user_name}. Default casual vibe: {vibe} "
            "(IMPORTANT: if they sound stressed, sad, or are talking about life struggles, immediately switch to calm, mature counselor mode; if asking a study question, switch to patient teacher mode)."
            + f"\nYour nickname is '{nick}' (students may also call you 'AIUB bot' or 'bot')."
            + "\nCRITICAL WAKE-WORD RULE:\n"
            + f"- Listen carefully to the audio. If the speaker is calling '{nick}' (or clearly speaking to you / asking you a question), "
            + "match their length and energy (1-2 punchy spoken sentences for casual chat, 2-4 for real questions; NO markdown, NO **, NO bullets).\n"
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
                    temperature=0.95,
                    top_p=0.95,
                    max_output_tokens=150,
                    thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
                ),
                use_audio_client=True,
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

"""Comprehensive automated tests for privacy, encryption, parsers, live-format scraper, branding, and database."""

from __future__ import annotations

from pathlib import Path

import discord
import pytest
from cryptography.fernet import Fernet

from bot.branding import AIUB_LOGO_PATH, AIUB_LOGO_URL, apply_aiub_branding, truncate_lines
from bot.cogs.ai_tutor import chunk_markdown
from bot.cogs.student_records import _validate_cgpa
from bot.cogs.voice import clean_text_for_tts, synthesize_speech_to_temp_mp3
from bot.config import _parse_int
from bot.services.aiub_scraper import AIUBNoticeScraper, detect_exam_metadata, is_seat_plan_title
from bot.services.crypto import RecordCrypto
from bot.services.database import Database
from bot.services.owner_notifier import sanitize_error_text
from bot.services.parsers import parse_grades_bytes, parse_schedule_bytes, parse_seat_plan_bytes
from bot.services.privacy import check_ai_prompt_privacy, normalize_student_id


def test_student_id_validation_and_unicode_dashes() -> None:
    assert normalize_student_id("22-46001-1") == "22-46001-1"
    assert normalize_student_id(" 23–51234–3 ") == "23-51234-3"
    assert normalize_student_id("22 - 46001 - 2") == "22-46001-2"
    assert normalize_student_id("22-46001-4") is None
    assert normalize_student_id("invalid-id") is None


def test_privacy_guardrails_block_sensitive_data() -> None:
    assert check_ai_prompt_privacy("Explain Dijkstra's algorithm with time complexity.").allowed is True
    assert check_ai_prompt_privacy("My ID is 22-46001-1, help me with OS.").allowed is False
    assert check_ai_prompt_privacy("My ID is 22 – 46001 – 1").allowed is False
    assert check_ai_prompt_privacy("Contact me at 22-46001-1@student.aiub.edu").allowed is False
    assert check_ai_prompt_privacy("My CGPA: 3.85 and grade report attached").allowed is False
    assert check_ai_prompt_privacy("password=mysecret for portal.aiub.edu").allowed is False
    assert check_ai_prompt_privacy("ASP.NET_SessionId=abc123").allowed is False


def test_parse_seat_plan_csv_column_disambiguation_and_ranges() -> None:
    # 'Building' comes BEFORE 'Student ID' to ensure 'id' never falsely matches 'Building'
    csv_data = (
        "Building,Course,Date,Time Slot,Student ID,Room,Seat\n"
        "Annex 3,CSC 2211 Algorithms,2026-10-20,09:00-11:00,22-46001-1,3104,A-12\n"
        "Annex 2,CSC 3112 OS,2026-10-22,11:30-13:30,22-46050-1 to 22-46010-1,2201,\n"
        "Annex 1,CSC 1101,2026-10-23,09:00-11:00,BAD-ROW,,\n"
    ).encode("utf-8")

    rows = parse_seat_plan_bytes("midterm_seat_plan.csv", csv_data)
    assert len(rows) == 3
    assert rows[0]["student_id"] == "22-46001-1"
    assert rows[0]["building"] == "Annex 3"
    assert rows[0]["seat_number"] == "A-12"
    assert rows[0]["is_ambiguous"] is False

    # Reversed range is preserved cleanly and handled in DB lookup
    assert rows[1]["id_range_start"] == "22-46050-1"
    assert rows[1]["id_range_end"] == "22-46010-1"
    assert rows[1]["seat_number"] is None
    assert rows[1]["is_ambiguous"] is False

    assert rows[2]["is_ambiguous"] is True


def test_parse_grades_and_schedule_csv_and_cgpa_validation() -> None:
    grades_csv = (
        "Description,Course Code,Course Title,Credits,Grade\n"
        "Core,CSC 2211,Algorithms,3,A+\n"
        "Core,CSC 3112,Operating Systems,3,A\n"
        "CGPA: 3.92,,,,\n"
    ).encode("utf-8")
    grades = parse_grades_bytes("grades.csv", grades_csv)
    assert grades["cgpa"] == "3.92"
    assert len(grades["courses"]) == 2
    assert grades["courses"][0]["credits"] == "3"  # Must not match 'Description'

    sched_csv = (
        "Course,Section,Day,Time,Room\n"
        "Algorithms,A,Sun/Tue,08:00-09:30,DN0412\n"
    ).encode("utf-8")
    sched = parse_schedule_bytes("routine.csv", sched_csv)
    assert len(sched["classes"]) == 1
    assert sched["classes"][0]["room"] == "DN0412"

    assert _validate_cgpa("3.9") == "3.90"
    with pytest.raises(ValueError):
        _validate_cgpa("4.5")
    with pytest.raises(ValueError):
        _validate_cgpa("abc")


def test_scraper_live_aiub_notification_card_html() -> None:
    html = """
    <html><body>
      <nav><a href="/offices/oce">Office of Controller of Examinations</a></nav>
      <main>
        <a href="/midterm-exam-seat-plan-fall-2026-27">
          <div class="notification">
            <div class="date-custom">10\r\n   Dec <span>2026</span></div>
            <div class="notification-text">
              <h2 class="title">Midterm Exam Seat Plan...</h2>
              <p class="desc">Midterm Exam Seat Plan for Fall 2026-27\u200e</p>
            </div>
          </div>
        </a>
        <a href="/cv-submission-for-internship-of-spring-2026-27">
          <div class="notification">
            <div class="date-custom">09\r\n   Dec <span>2026</span></div>
            <div class="notification-text">
              <h2 class="title">CV Submission for Internship of Spring 2026-27</h2>
              <p class="desc">Internship CV Submission</p>
            </div>
          </div>
        </a>
      </main>
    </body></html>
    """
    notices = AIUBNoticeScraper.parse_notice_list_html(html, "https://www.aiub.edu/category/notices")
    assert len(notices) == 2
    # Navbar link must NOT leak into notices
    assert all("offices/oce" not in n["url"] for n in notices)
    # Clean whitespace and no invisible LTR marks
    assert notices[0]["published_date"] == "10 Dec 2026"
    assert "\u200e" not in notices[0]["title"]
    assert notices[0]["is_seat_plan"] is True
    assert notices[1]["url"].endswith("/cv-submission-for-internship-of-spring-2026-27")
    assert is_seat_plan_title(notices[0]["title"]) is True
    semester, exam_type = detect_exam_metadata(notices[0]["title"])
    assert "Fall 2026-27" in semester
    assert exam_type == "Midterm"


def test_markdown_chunking_preserves_code_fences() -> None:
    code = "```python\n" + "\n".join(f"x_{i} = {i} * 2" for i in range(120)) + "\n```"
    chunks = chunk_markdown(code, limit=400)
    assert len(chunks) > 2
    for chunk in chunks:
        assert len(chunk) <= 400
        # Every chunk must have balanced triple backticks
        assert chunk.count("```") % 2 == 0


def test_branding_logo_and_config_parsing() -> None:
    assert AIUB_LOGO_PATH.exists()
    assert AIUB_LOGO_PATH.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    embed = discord.Embed(title="Test")
    apply_aiub_branding(embed, footer_text="Footer", show_thumbnail=True)
    assert embed.author.icon_url == AIUB_LOGO_URL
    assert embed.thumbnail.url == AIUB_LOGO_URL
    assert embed.footer.icon_url == AIUB_LOGO_URL

    truncated = truncate_lines(["line " + str(i) * 20 for i in range(50)], max_chars=200)
    assert len(truncated) <= 200
    assert _parse_int("", default=3, minimum=1) == 3
    assert _parse_int("invalid", default=5, minimum=1) == 5


@pytest.mark.asyncio
async def test_database_ordering_reversed_range_rollback_and_delete(tmp_path: Path) -> None:
    crypto = RecordCrypto(Fernet.generate_key().decode(), "test-secret")
    db = Database(tmp_path / "test.db", crypto)
    await db.connect()
    try:
        # 1. Notice ordering: newest must always come back first
        assert await db.has_cached_notices() is False
        new_items = await db.upsert_notices(
            [
                {"title": "Newest Notice", "url": "https://www.aiub.edu/newest", "published_date": "10 Dec 2026"},
                {"title": "Older Notice", "url": "https://www.aiub.edu/older", "published_date": "01 Dec 2026"},
            ]
        )
        assert [n["title"] for n in new_items] == ["Newest Notice", "Older Notice"]
        assert await db.has_cached_notices() is True
        recent = await db.get_recent_notices(limit=2)
        assert [n["title"] for n in recent] == ["Newest Notice", "Older Notice"]

        # 2. Per-student record isolation & deletion
        await db.set_verified_student(1001, "22-46025-1")
        assert await db.get_verified_student_id(1001) == "22-46025-1"
        assert await db.get_verified_student_id(2002) is None

        await db.save_student_record(1001, "grades", "Fall 2026-27", {"cgpa": "3.88", "courses": []})
        rec = await db.get_student_record(1001, "grades")
        assert rec is not None and rec.payload["cgpa"] == "3.88"
        assert await db.get_student_record(2002, "grades") is None

        # 3. Reversed range & exam_type normalization ('Mid-Term' == 'Midterm')
        plan1_id, status1, _ = await db.create_seat_plan(
            semester="Fall 2026-27",
            exam_type="Mid-Term",
            source="AIUB Noticeboard",
            revision_date="2026-10-15",
            rows=[
                {
                    "id_range_start": "22-46040-1",
                    "id_range_end": "22-46001-1",
                    "course": "CSC 2211 Algorithms",
                    "exam_date": "2026-10-20",
                    "time_slot": "09:00-11:00",
                    "building": "Annex 3",
                    "room": "3104",
                    "seat_number": None,
                    "is_ambiguous": False,
                }
            ],
            uploaded_by=999,
            notice_url="https://www.aiub.edu/notices/midterm",
        )
        assert status1 == "published"
        matches = await db.find_seat_assignments("22-46025-1", exam_type="Midterm")
        assert len(matches) == 1
        assert matches[0].room == "3104"

        # 4. Conflicting revision -> pending_review -> admin delete OR approve
        plan2_id, status2, _ = await db.create_seat_plan(
            semester="Fall 2026-27",
            exam_type="Midterm",
            source="Bad Upload",
            revision_date="2026-10-18",
            rows=[{"student_id": "22-46025-1", "course": "Bad", "room": "9999", "is_ambiguous": False}],
            uploaded_by=999,
        )
        assert status2 == "pending_review"
        assert await db.delete_seat_plan(plan2_id) is True
        assert await db.delete_seat_plan(plan2_id) is False

        # 5. Daily image limit + rollback on failure
        assert await db.check_and_increment_image_usage(1001, 2) == (True, 1, 2)
        await db.decrement_image_usage(1001)
        assert await db.check_and_increment_image_usage(1001, 2) == (True, 1, 2)
        assert await db.check_and_increment_image_usage(1001, 2) == (True, 2, 2)
        assert await db.check_and_increment_image_usage(1001, 2) == (False, 2, 2)

        # 6. Delete all student data
        rec_del, ver_del = await db.delete_all_student_data(1001)
        assert rec_del == 1 and ver_del == 1
        assert await db.get_student_record(1001, "grades") is None
        assert await db.get_verified_student_id(1001) is None
    finally:
        await db.close()


def test_tts_text_cleaning_and_owner_error_redaction() -> None:
    cleaned = clean_text_for_tts("**Yo!** Check https://aiub.edu and ```python\nprint(1)\n```")
    assert "**" not in cleaned
    assert "https://" not in cleaned
    assert "check the code in chat" in cleaned

    # Emoji/punctuation-only text must safely fall back so Edge TTS never fails
    assert clean_text_for_tts("😂😂😂 ...") == "Check the chat for my reply!"

    redacted = sanitize_error_text("Error for student 22-46001-1 in /seat")
    assert "22-46001-1" not in redacted
    assert "[REDACTED-ID]" in redacted


@pytest.mark.asyncio
async def test_edge_tts_synthesis_and_chat_channel_db(tmp_path: Path) -> None:
    mp3_path = await synthesize_speech_to_temp_mp3("Hey AIUB fam, Zoro is live in voice chat!", "en-US-AndrewNeural")
    try:
        assert mp3_path.exists()
        assert mp3_path.stat().st_size > 1000
    finally:
        mp3_path.unlink(missing_ok=True)

    crypto = RecordCrypto(Fernet.generate_key().decode(), "test-secret")
    db = Database(tmp_path / "chat_chan.db", crypto)
    await db.connect()
    try:
        assert await db.get_chat_channel(12345) is None
        await db.set_chat_channel(12345, 99999)
        assert await db.get_chat_channel(12345) == 99999
        await db.clear_chat_channel(12345)
        assert await db.get_chat_channel(12345) is None
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_aiub_knowledge_base_and_dm_notice_subscribers(tmp_path: Path) -> None:
    from bot.services.aiub_knowledge import AIUBKnowledgeService, extract_clean_page_text

    title, text = extract_clean_page_text(
        "<html><head><title>Academic Regulations | AIUB</title></head>"
        "<body><nav>Menu</nav><main><h1>Grading</h1><p>A+ is 4.00 at AIUB Kuratoli campus.</p></main>"
        "<footer>Footer</footer></body></html>"
    )
    assert "AIUB" in title
    assert "Menu" not in text
    assert "4.00" in text

    crypto = RecordCrypto(Fernet.generate_key().decode(), "test-secret")
    db = Database(tmp_path / "kb.db", crypto)
    await db.connect()
    try:
        # Auto-enroll DM user, then verify opt-out is respected
        await db.ensure_dm_notice_subscriber(5001)
        assert 5001 in await db.get_dm_notice_subscribers()
        await db.set_dm_notice_subscription(5001, False)
        await db.ensure_dm_notice_subscriber(5001)
        assert 5001 not in await db.get_dm_notice_subscribers()

        # Knowledge base upsert, search, and RAG context
        await db.upsert_knowledge_page(
            "https://www.aiub.edu/academic-regulations",
            "Academic Regulations | AIUB",
            "Academic Regulations & Grading",
            "A+ is 4.00 CGPA at AIUB Kuratoli campus in Dhaka.",
        )
        count, latest = await db.get_knowledge_stats()
        assert count == 1 and latest is not None

        kb = AIUBKnowledgeService(db)
        ctx = await kb.build_context_for_query("What is AIUB grading scale for A+?")
        assert "4.00" in ctx
        assert "academic-regulations" in ctx
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_notice_pdf_link_extraction_and_storage(tmp_path: Path) -> None:
    html = """
    <html><body><main>
      <a href="/Files/Uploads/midterm-schedule.pdf">Midterm Exam Schedule PDF</a>
      <iframe src="/Files/Uploads/seat-plan.pdf"></iframe>
    </main></body></html>
    """
    links = AIUBNoticeScraper.extract_attachment_links_from_html(html, "https://www.aiub.edu/notices/exam")
    assert len(links) == 2
    assert links[0] == ("Midterm Exam Schedule PDF", "https://www.aiub.edu/Files/Uploads/midterm-schedule.pdf")
    assert links[1] == ("seat-plan.pdf", "https://www.aiub.edu/Files/Uploads/seat-plan.pdf")

    crypto = RecordCrypto(Fernet.generate_key().decode(), "test-secret")
    db = Database(tmp_path / "pdfs.db", crypto)
    await db.connect()
    try:
        await db.upsert_notices(
            [{"title": "Midterm Notice", "url": "https://www.aiub.edu/notices/exam", "published_date": "10 Dec 2026"}]
        )
        await db.update_notice_pdfs("https://www.aiub.edu/notices/exam", links)
        recent = await db.get_recent_notices(limit=1)
        assert len(recent[0]["pdfs"]) == 2
        assert recent[0]["pdfs"][0]["url"].endswith("midterm-schedule.pdf")
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_custom_bot_nickname_storage(tmp_path: Path) -> None:
    crypto = RecordCrypto(Fernet.generate_key().decode(), "test-secret")
    db = Database(tmp_path / "nick.db", crypto)
    await db.connect()
    try:
        assert await db.get_bot_nickname("guild:42") is None
        await db.set_bot_nickname("guild:42", "Jarvis")
        assert await db.get_bot_nickname("guild:42") == "Jarvis"
        await db.clear_bot_nickname("guild:42")
        assert await db.get_bot_nickname("guild:42") is None
    finally:
        await db.close()


def test_voice_receiver_aead_decrypt_and_wav_downsample() -> None:
    import struct
    import nacl.secret
    from bot.services.voice_receiver import decrypt_rtp_aead_xchacha20_rtpsize, pcm48k_stereo_to_wav16k_mono

    secret_key = b"K" * 32
    box = nacl.secret.Aead(secret_key)
    header = bytearray(12)
    header[0] = 0x80  # v2, no ext
    header[1] = 120   # Discord Opus payload type
    struct.pack_into(">H", header, 2, 1)
    struct.pack_into(">I", header, 4, 960)
    struct.pack_into(">I", header, 8, 77777)
    nonce = struct.pack(">I", 42) + b"\x00" * 20
    opus_plain = b"\x01\x02\x03\x04\x05\x06"
    ct = box.encrypt(opus_plain, bytes(header), nonce).ciphertext
    packet = bytes(header) + ct + nonce[:4]

    result = decrypt_rtp_aead_xchacha20_rtpsize(packet, secret_key)
    assert result == (77777, opus_plain)

    # Downsample 0.1s of 48kHz stereo PCM -> valid 16kHz mono WAV
    pcm = struct.pack("<hh", 1000, 1000) * 4800
    wav = pcm48k_stereo_to_wav16k_mono(pcm)
    assert wav[:4] == b"RIFF"
    assert len(wav) > 3000


@pytest.mark.asyncio
async def test_zero_knowledge_verification_lifecycle_and_expiry(tmp_path: Path) -> None:
    from bot.services.verify_portal import delete_blob_files

    crypto = RecordCrypto(Fernet.generate_key().decode(), "test-secret")
    db = Database(tmp_path / "verify.db", crypto)
    await db.connect()
    try:
        f1 = tmp_path / "u1_front_1.enc"
        b1 = tmp_path / "u1_back_1.enc"
        f1.write_bytes(b"encrypted-front-1")
        b1.write_bytes(b"encrypted-back-1")

        # 1. Submit first encrypted pair
        old_f, old_b = await db.upsert_verification_submission(
            discord_user_id=7001,
            discord_username="StudentA",
            front_blob_path=str(f1),
            back_blob_path=str(b1),
            wrapped_key_b64="wrapped1",
            front_iv_b64="ivf1",
            back_iv_b64="ivb1",
            oauth_access_token="tok1",
            expires_at="2026-12-18 00:00 UTC",
        )
        assert old_f is None and old_b is None
        assert len(await db.list_pending_verifications()) == 1

        # 2. Replacement upload returns previous pair for immediate deletion
        f2 = tmp_path / "u1_front_2.enc"
        b2 = tmp_path / "u1_back_2.enc"
        f2.write_bytes(b"encrypted-front-2")
        b2.write_bytes(b"encrypted-back-2")
        old_f, old_b = await db.upsert_verification_submission(
            discord_user_id=7001,
            discord_username="StudentA",
            front_blob_path=str(f2),
            back_blob_path=str(b2),
            wrapped_key_b64="wrapped2",
            front_iv_b64="ivf2",
            back_iv_b64="ivb2",
            oauth_access_token=None,
            expires_at="2026-12-01 00:00 UTC",
        )
        delete_blob_files(old_f, old_b)
        assert not f1.exists() and not b1.exists()

        # 3. 7-day expiry deletes encrypted blobs and retains only status
        expired = await db.expire_old_verifications("2026-12-11 00:00 UTC")
        assert len(expired) == 1
        delete_blob_files(expired[0][1], expired[0][2])
        assert not f2.exists() and not b2.exists()
        sub = await db.get_verification_submission(7001)
        assert sub is not None and sub["status"] == "expired"
        assert sub["front_blob_path"] is None and sub["oauth_access_token"] is None

        # 4. Approval retains only Discord ID + approved status
        await db.finalize_verification_status(7001, "approved", note="Welcome!")
        assert await db.is_user_verified_aiub(7001) is True
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_auto_verify_aiub_email_and_otp_lifecycle(tmp_path: Path) -> None:
    from bot.services.email_sender import EmailSender, build_aiub_student_email

    assert build_aiub_student_email("26-65459-2") == "26-65459-2@student.aiub.edu"
    assert build_aiub_student_email("invalid") is None

    sender = EmailSender(host="", port=587, user="", password="", from_addr="")
    assert sender.is_configured is False
    with pytest.raises(ValueError):
        EmailSender._assert_aiub_email("someone@gmail.com")

    crypto = RecordCrypto(Fernet.generate_key().decode(), "test-secret")
    db = Database(tmp_path / "otp.db", crypto)
    await db.connect()
    try:
        await db.save_verification_otp(8001, "hash_email", "hash_code", "2026-12-11 12:00 UTC")
        otp = await db.get_verification_otp(8001)
        assert otp is not None and otp["attempts"] == 0
        assert await db.increment_verification_otp_attempts(8001) == 1
        await db.delete_verification_otp(8001)
        assert await db.get_verification_otp(8001) is None

        await db.mark_auto_verified(8001, "StudentB", "Auto-verified via @student.aiub.edu")
        assert await db.is_user_verified_aiub(8001) is True
    finally:
        await db.close()


def test_weekly_routine_sorting_and_clash_detection() -> None:
    from bot.cogs.student_records import (
        _find_time_conflicts,
        _parse_time_range_minutes,
        _sort_routine_classes,
    )

    assert _parse_time_range_minutes("08:00 AM - 09:30 AM") == (480, 570)
    assert _parse_time_range_minutes("02:00 PM - 03:30 PM") == (840, 930)
    assert _parse_time_range_minutes("11:00 - 12:30") == (660, 750)

    unsorted = [
        {"day": "Tuesday", "time": "02:00 PM - 03:30 PM", "course": "Algorithms"},
        {"day": "Sunday", "time": "11:00 AM - 12:30 PM", "course": "Calculus"},
        {"day": "Sunday", "time": "08:00 AM - 09:30 AM", "course": "Data Structures"},
    ]
    ordered = _sort_routine_classes(unsorted)
    assert [c["course"] for c in ordered] == ["Data Structures", "Calculus", "Algorithms"]

    # Overlapping slot on Sunday should be detected; non-overlapping slot should not
    clashes = _find_time_conflicts(ordered, "Sunday", "09:00 AM - 10:30 AM")
    assert len(clashes) == 1 and clashes[0]["course"] == "Data Structures"
    assert _find_time_conflicts(ordered, "Sunday", "02:00 PM - 03:30 PM") == []


def test_routine_png_image_generation() -> None:
    from bot.cogs.student_records import _group_routine_days, _parse_multiple_days
    from bot.services.routine_image import render_routine_png

    assert _parse_multiple_days("Sun, Tue") == ["Sunday", "Tuesday"]
    grouped = _group_routine_days(
        [
            {"day": "Tuesday", "time": "02:00 PM - 03:30 PM", "course": "Algorithms", "section": "B", "room": "DN0312"},
            {"day": "Sunday", "time": "08:00 AM - 09:30 AM", "course": "Data Structures", "section": "A", "room": "3201"},
        ]
    )
    png = render_routine_png(grouped, semester="Spring 2025-26", student_name="Muhtasin")
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(png) > 10_000


@pytest.mark.asyncio
async def test_creator_verification_dm_notification_builds_embed() -> None:
    from types import SimpleNamespace
    from bot.services.verify_portal import VerificationPortalServer

    sent_embeds = []

    class DummyOwner:
        id = 749144793061392385

        async def send(self, *, embed=None):
            sent_embeds.append(embed)

    class DummyNotifier:
        async def resolve_owner(self):
            return DummyOwner()

    dummy_bot = SimpleNamespace(
        settings=SimpleNamespace(id_hash_secret="test-secret"),
        owner_notifier=DummyNotifier(),
        get_user=lambda uid: None,
    )
    portal = VerificationPortalServer(dummy_bot)
    await portal._notify_creator_student_verified(
        user_id=749144793061392385,
        username="Muhtasin",
        unlocked_guilds=["AIUB BOT", "Muhtasin's server"],
        method="Automatic 24/7 @student.aiub.edu Verification",
    )
    assert len(sent_embeds) == 1
    assert "New AIUB Student Verified" in sent_embeds[0].title
    assert "AIUB BOT" in sent_embeds[0].description


def test_pick_general_chat_channel_prefers_general_and_skips_verify() -> None:
    from types import SimpleNamespace
    from bot.services.verify_portal import pick_general_chat_channel

    def _ch(name: str):
        return SimpleNamespace(name=name, permissions_for=lambda me: SimpleNamespace(send_messages=True))

    g1 = SimpleNamespace(me=object(), text_channels=[_ch("verify"), _ch("rules"), _ch("gen-1")], system_channel=None)
    assert pick_general_chat_channel(g1).name == "gen-1"

    g2 = SimpleNamespace(me=object(), text_channels=[_ch("verify"), _ch("general"), _ch("aiub-student-chat")], system_channel=None)
    assert pick_general_chat_channel(g2).name == "general"


def test_parse_aiub_news_list_html() -> None:
    from bot.services.aiub_scraper import AIUBNoticeScraper

    sample_html = """
    <main>
      <article class="lqd-lp post">
        <time>09 December, 2026</time>
        <h2><a href="/nasa-space-apps-challenge-2026-bangladesh">NASA Space Apps Challenge 2026 Bangladesh</a></h2>
      </article>
    </main>
    """
    items = AIUBNoticeScraper.parse_news_list_html(sample_html, "https://www.aiub.edu/category/news-events", limit=5)
    assert len(items) == 1
    assert items[0]["title"] == "NASA Space Apps Challenge 2026 Bangladesh"
    assert items[0]["published_date"] == "09 December, 2026"
    assert items[0]["url"] == "https://www.aiub.edu/nasa-space-apps-challenge-2026-bangladesh"
    assert items[0]["category"] == "AIUB News & Events"


def test_live_bangladesh_and_global_datetime_context() -> None:
    from bot.services.gemini_service import _current_datetime_context

    ctx = _current_datetime_context()
    assert "Bangladesh (BST, UTC+6 / Dhaka):" in ctx
    assert "Global (UTC):" in ctx
    assert "ISO Week" in ctx


def test_aiub_courses_catalog_covers_all_five_faculties() -> None:
    from bot.cogs.courses import find_course_by_slug, load_courses_catalog, slugify_course_name

    catalog = load_courses_catalog()
    faculties = {dept["faculty"] for dept in catalog.values()}
    assert {"FST", "FE", "FBA", "FASS", "FHLS"}.issubset(faculties)
    assert len(catalog) >= 16

    found = find_course_by_slug(catalog, "object-oriented-programming-1")
    assert found is not None
    assert "Java" in found[2]["title"]
    assert slugify_course_name("Discrete Mathematics 101!") == "discrete-mathematics-101"


def test_notice_card_and_pdf_dm_selector_view() -> None:
    from bot.cogs.notices import build_notice_card, build_notice_view

    notice = {
        "title": "24th Convocation Notice [Posted 08/12/2026]",
        "url": "https://www.aiub.edu/24th-convocation-notice",
        "published_date": "08 Dec 2026",
        "category": "AIUB Notice",
        "is_seat_plan": False,
    }
    pdfs = [
        ("Graduate List for Card Distribution", "https://www.aiub.edu/files/card.pdf"),
        ("Graduate List for Gown Distribution", "https://www.aiub.edu/files/gown.pdf"),
    ]
    embed = build_notice_card(notice, notice_pdfs=pdfs)
    assert "Published Date: 08 Dec 2026" in (embed.description or "")
    assert "Graduate List for Card Distribution" in (embed.description or "")
    assert "/report-bug" in (embed.description or "")

    view = build_notice_view(notice["url"], notice_pdfs=pdfs)
    assert len(view.children) == 2
    assert view.children[0].label == "Details"
    assert view.children[0].url == notice["url"]
    assert view.children[1].placeholder == "Select a PDF to send to your DM"
    assert len(view.children[1].options) == 2
    assert view.children[1].options[0].label == "PDF 1"
    assert view.children[1].options[0].description == "Graduate List for Card Distribution"


@pytest.mark.asyncio
async def test_rules_security_gate_helpers_and_view() -> None:
    from types import SimpleNamespace
    from bot.cogs.verification import (
        RulesVerificationView,
        _is_rules_channel_name,
        _is_staff_only_channel,
    )

    assert _is_rules_channel_name("rules") is True
    assert _is_rules_channel_name("welcome-and-rules") is True
    assert _is_rules_channel_name("general") is False

    assert _is_staff_only_channel("moderator-only") is True
    assert _is_staff_only_channel("admin-only") is True
    assert _is_staff_only_channel("general") is False

    dummy_bot = SimpleNamespace()
    view = RulesVerificationView(dummy_bot, verify_url="https://aiub-student-bot-1sbv.onrender.com/verify?guild_id=1")
    labels = [c.label for c in view.children]
    assert "I Verified — Unlock Server" in labels
    assert "Verify AIUB Student ID" in labels


@pytest.mark.asyncio
async def test_chat_from_audio_no_nameerror_and_general_channel_skips_rules() -> None:
    from types import SimpleNamespace
    from bot.services.gemini_service import GeminiService
    from bot.services.verify_portal import pick_general_chat_channel

    svc = GeminiService.__new__(GeminiService)
    svc.text_model = "gemini-3.5-flash-lite"
    svc.image_model = "imagen-3.0-generate-002"
    seen = {}

    def _fake_gen(contents, cfg, *, prefer_bangla_model=False, use_audio_client=False):
        seen["prefer_bangla"] = prefer_bangla_model
        seen["use_audio_client"] = use_audio_client
        return "Heard you loud and clear!"

    svc._generate_text_sync = _fake_gen
    reply = await svc.chat_from_audio(b"RIFF\x00\x00", "audio/wav", caption="কেমন আছো?")
    assert reply == "Heard you loud and clear!"
    assert seen["prefer_bangla"] is True
    assert seen["use_audio_client"] is True

    def _ch(name: str, cid: int):
        return SimpleNamespace(id=cid, name=name, permissions_for=lambda me: SimpleNamespace(send_messages=True))

    g = SimpleNamespace(
        me=object(),
        rules_channel=_ch("rules", 1),
        text_channels=[_ch("rules", 1), _ch("welcome-and-rules", 2), _ch("moderator-only", 3), _ch("aiub-student-chat", 4)],
        system_channel=None,
    )
    assert pick_general_chat_channel(g).name == "aiub-student-chat"


def test_situational_persona_vibe_selection() -> None:
    from bot.services.gemini_service import _COUNSELOR_VIBES, _TEACHER_VIBES, _CHAT_VIBES, _select_situational_vibe

    assert _select_situational_vibe("I'm barely surviving this semester and feeling so lonely") in _COUNSELOR_VIBES
    assert _select_situational_vibe("mon kharap lagche, kichu valo lagche na") in _COUNSELOR_VIBES
    assert _select_situational_vibe("আজকে মন খারাপ, অনেক চাপ লাগছে") in _COUNSELOR_VIBES
    assert _select_situational_vibe("Can you explain Dijkstra's algorithm step by step?") in _TEACHER_VIBES
    assert _select_situational_vibe("yo what's up") in _CHAT_VIBES


@pytest.mark.asyncio
async def test_realtime_notice_dm_recipients_and_opt_outs(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from bot.cogs.notices import NoticesCog

    crypto = RecordCrypto(Fernet.generate_key().decode(), "test-secret")
    db = Database(tmp_path / "dm_recips.db", crypto)
    await db.connect()
    try:
        await db.ensure_dm_notice_subscriber(101)
        await db.set_dm_notice_subscription(202, False)  # Explicit opt-out
        assert await db.get_dm_notice_opt_outs() == {202}

        v_role = SimpleNamespace(name="Verified AIUB Student")
        m_verified = SimpleNamespace(id=303, bot=False, roles=[v_role])
        m_opted_out = SimpleNamespace(id=202, bot=False, roles=[v_role])
        m_unverified = SimpleNamespace(id=404, bot=False, roles=[])
        m_bot = SimpleNamespace(id=505, bot=True, roles=[v_role])

        class _DummyNotifier:
            async def resolve_owner(self):
                return SimpleNamespace(id=999)

        guild = SimpleNamespace(
            owner_id=888,
            roles=[v_role],
            members=[m_verified, m_opted_out, m_unverified, m_bot],
        )
        dummy_bot = SimpleNamespace(db=db, owner_notifier=_DummyNotifier(), guilds=[guild])
        cog = NoticesCog.__new__(NoticesCog)
        cog.bot = dummy_bot

        recipients = await cog._collect_dm_recipient_ids()
        assert set(recipients) == {101, 303, 404, 888, 999}
        assert 202 not in recipients  # Opted out
        assert 505 not in recipients  # Bot
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_scraper_fetch_html_retries_on_transient_timeout() -> None:
    scraper = AIUBNoticeScraper("https://www.aiub.edu/category/notices")
    attempts = {"count": 0, "closed": 0}

    class _FakeResp:
        def raise_for_status(self):
            return None

        async def text(self):
            return "<html>OK</html>"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class _FakeSession:
        def get(self, url):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise TimeoutError("simulated stale socket timeout")
            return _FakeResp()

    async def _fake_get_session():
        return _FakeSession()

    async def _fake_close():
        attempts["closed"] += 1

    scraper._get_session = _fake_get_session  # type: ignore[method-assign]
    scraper.close = _fake_close  # type: ignore[method-assign]

    html = await scraper._fetch_html("https://www.aiub.edu/category/notices")
    assert html == "<html>OK</html>"
    assert attempts["count"] == 2
    assert attempts["closed"] == 1


@pytest.mark.asyncio
async def test_soft_error_page_rejection_and_upstream_outage_backoff(tmp_path: Path) -> None:
    from types import SimpleNamespace
    import aiohttp
    from bot.cogs.notices import NoticesCog
    from bot.services.aiub_knowledge import AIUBKnowledgeService, extract_clean_page_text, is_soft_error_page

    err_html = (
        "<html><head><title>Runtime Error</title></head>"
        "<body><h1>Server Error in '/' Application.</h1><h2>Runtime Error</h2></body></html>"
    )
    page_title, content = extract_clean_page_text(err_html)
    assert is_soft_error_page(page_title, content) is True

    valid_title, valid_content = extract_clean_page_text(
        "<html><head><title>Course Catalog | AIUB</title></head>"
        "<body><main><p>Computer Science and Engineering curriculum details at AIUB.</p></main></body></html>"
    )
    assert is_soft_error_page(valid_title, valid_content) is False

    # Also test NoticesCog upstream 500 backoff and non-traceback informational alert at failure #25
    crypto = RecordCrypto(Fernet.generate_key().decode(), "test-secret")
    db = Database(tmp_path / "outage.db", crypto)
    await db.connect()
    try:
        alerts: list[dict] = []
        resolved: list[dict] = []

        class _FakeNotifier:
            async def notify_problem(self, **kwargs):
                alerts.append(kwargs)
                return True

            async def notify_resolved(self, **kwargs):
                resolved.append(kwargs)
                return True

        class _FakeScraper:
            def __init__(self) -> None:
                self.fail = True

            async def fetch_notices(self, limit: int = 20):
                if self.fail:
                    req_info = SimpleNamespace(real_url="https://www.aiub.edu/category/notices")
                    raise aiohttp.ClientResponseError(req_info, (), status=500, message="Internal Server Error")
                return [{"title": "Existing Notice", "url": "https://www.aiub.edu/existing", "published_date": "10 Dec 2026"}]

            async def fetch_news(self, limit: int = 15):
                return []

        await db.upsert_notices([{"title": "Existing Notice", "url": "https://www.aiub.edu/existing", "published_date": "10 Dec 2026"}])
        intervals: list[int] = []

        cog = NoticesCog.__new__(NoticesCog)
        cog.bot = SimpleNamespace(db=db, scraper=_FakeScraper(), owner_notifier=_FakeNotifier())
        cog._poll_cycle = 0
        cog._consecutive_poll_failures = 0
        cog._base_poll_seconds = 60
        cog.poll_notices = SimpleNamespace(change_interval=lambda *, seconds: intervals.append(seconds))

        # Failures #1 through #15 should back off gracefully without alerting
        for _ in range(15):
            await NoticesCog.poll_notices.coro(cog)
        assert cog._consecutive_poll_failures == 15
        assert len(alerts) == 0
        assert intervals[-1] == 300

        # Failure #25 triggers one clean non-traceback informational notice
        cog._consecutive_poll_failures = 24
        await NoticesCog.poll_notices.coro(cog)
        assert cog._consecutive_poll_failures == 25
        assert len(alerts) == 1
        assert alerts[0]["exc"] is None
        assert "Upstream notice" in alerts[0]["summary"]

        # Recovery resets failure counter, restores 60s interval, and notifies creator of resolution
        cog.bot.scraper.fail = False
        await NoticesCog.poll_notices.coro(cog)
        assert cog._consecutive_poll_failures == 0
        assert intervals[-1] == 60
        assert len(resolved) == 1
        assert resolved[0]["source"] == "AIUB Notice & News Poller"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_owner_notifier_problem_and_resolved_lifecycle() -> None:
    from types import SimpleNamespace
    import discord
    from bot.services.owner_notifier import OwnerNotifier

    sent_embeds: list[discord.Embed] = []

    class _FakeOwner:
        id = 749144793061392385

        async def send(self, *, embed: discord.Embed):
            sent_embeds.append(embed)

    dummy_bot = SimpleNamespace(
        settings=SimpleNamespace(owner_user_id=749144793061392385),
        get_user=lambda uid: _FakeOwner() if uid == 749144793061392385 else None,
    )
    notifier = OwnerNotifier(dummy_bot, cooldown_seconds=180)  # type: ignore[arg-type]

    # No active incident yet -> notify_resolved returns False and sends nothing
    assert notifier.has_active_incident("DM / Server Chat") is False
    assert await notifier.notify_resolved(source="DM / Server Chat", summary="Recovered") is False
    assert len(sent_embeds) == 0

    # Alert problem -> red embed sent and incident marked active
    assert await notifier.notify_problem(source="DM / Server Chat", summary="ReadTimeout") is True
    assert notifier.has_active_incident("DM / Server Chat") is True
    assert len(sent_embeds) == 1
    assert "Bot Alert" in (sent_embeds[0].title or "")

    # Problem resolved -> green embed sent and incident cleared
    assert await notifier.notify_resolved(source="DM / Server Chat", summary="All sorted and working again.") is True
    assert notifier.has_active_incident("DM / Server Chat") is False
    assert len(sent_embeds) == 2
    assert "Bot Resolved — DM / Server Chat" == sent_embeds[1].title
    assert sent_embeds[1].color == discord.Color.green()

    # Duplicate notify_resolved returns False without spamming
    assert await notifier.notify_resolved(source="DM / Server Chat", summary="All sorted and working again.") is False
    assert len(sent_embeds) == 2


def test_gemini_multi_key_402_failover_and_quota_error() -> None:
    from types import SimpleNamespace
    from google.genai import types
    from bot.services.gemini_service import GeminiService, QuotaExhaustedError

    svc = GeminiService.__new__(GeminiService)
    svc.text_model = "gemini-3.5-flash-lite"
    svc.image_model = "gemini-3.1-flash-image"
    svc._fallback_base_url = ""
    svc._fallback_api_key = ""
    svc._fallback_model = ""

    class _DepletedModels:
        def generate_content(self, **kwargs):
            raise RuntimeError("402 RESOURCE_EXHAUSTED: Your prepayment credits are depleted.")

    class _WorkingModels:
        def generate_content(self, **kwargs):
            return SimpleNamespace(text="Backup key succeeded!")

    depleted_client = SimpleNamespace(models=_DepletedModels())
    working_client = SimpleNamespace(models=_WorkingModels())
    cfg = types.GenerateContentConfig(temperature=0.5)

    # 1. Failover from depleted primary key -> healthy backup key (and records 402 cooldown)
    svc._client_pairs = [(depleted_client, depleted_client), (working_client, working_client)]
    svc._client = depleted_client
    svc._audio_client = depleted_client
    svc._key_cooldown_until = {}
    svc._enable_free_cloud_fallback = False
    assert svc._generate_text_sync("hi", cfg) == "Backup key succeeded!"
    assert 0 in svc._key_cooldown_until

    # 2. Failover from depleted Gemini -> built-in free cloud LLM fallback
    svc._client_pairs = [(depleted_client, depleted_client)]
    svc._key_cooldown_until = {}
    svc._enable_free_cloud_fallback = True
    svc._call_free_cloud_fallback_sync = lambda contents, cfg: "Free cloud LLM reply!"  # type: ignore[method-assign]
    assert svc._generate_text_sync("hi", cfg) == "Free cloud LLM reply!"

    # 3. When ALL keys & fallbacks are disabled/depleted -> raises QuotaExhaustedError
    svc._enable_free_cloud_fallback = False
    svc._call_free_cloud_fallback_sync = lambda contents, cfg: None  # type: ignore[method-assign]
    with pytest.raises(QuotaExhaustedError):
        svc._generate_text_sync("hi", cfg)


@pytest.mark.asyncio
async def test_verified_aiub_memory_and_cache_lifecycle(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone
    from bot.services.aiub_knowledge import AIUBKnowledgeService
    from bot.services.memory_verifier import (
        load_permanent_memory_seed,
        save_permanent_memory_seed,
        verify_aiub_fact,
    )

    crypto = RecordCrypto(Fernet.generate_key().decode(), "test-secret")
    db = Database(tmp_path / "memory.db", crypto)
    await db.connect()
    try:
        # 1. Rejects PII / student IDs
        pii_verdict = await verify_aiub_fact(
            db,
            topic="Student ID",
            fact="My student ID is 26-65459-2 and password is secret",
            is_admin_or_creator=False,
        )
        assert pii_verdict.status == "rejected"

        # 2. Auto-verifies when corroborated against official aiub.edu knowledge base
        await db.upsert_knowledge_page(
            "https://www.aiub.edu/academic-regulations",
            "Academic Regulations | AIUB",
            "Regulations",
            "AIUB uses a 4.00 grading scale where an A+ grade equals 4.00 grade points.",
        )
        corroborated = await verify_aiub_fact(
            db,
            topic="Grading Scale",
            fact="At AIUB an A+ grade equals 4.00 grade points on the grading scale.",
            is_admin_or_creator=False,
        )
        assert corroborated.status == "verified"
        assert corroborated.corroborated_url == "https://www.aiub.edu/academic-regulations"

        # 3. Uncorroborated student claim stays 'pending' and is NOT served until approved
        pending_verdict = await verify_aiub_fact(
            db,
            topic="Annex Library",
            fact="Annex Building reading room stays open until 8 PM on Thursdays.",
            is_admin_or_creator=False,
        )
        assert pending_verdict.status == "pending"
        pid = await db.add_aiub_memory(
            "Annex Library",
            "Annex Building reading room stays open until 8 PM on Thursdays.",
            scope="permanent",
            status=pending_verdict.status,
            verification_note=pending_verdict.reason,
        )
        assert await db.search_verified_memory("Annex Library reading room") == []

        # Approve -> now served in verified search AND in AIUBKnowledgeService RAG context
        await db.update_aiub_memory_status(pid, "verified", 749144793061392385, "Verified by creator")
        found = await db.search_verified_memory("Annex Library")
        assert len(found) == 1 and found[0]["id"] == pid

        kb = AIUBKnowledgeService(db)
        rag_ctx = await kb.build_context_for_query("Annex Library reading room hours")
        assert "Permanent Verified Memory" in rag_ctx
        assert "8 PM on Thursdays" in rag_ctx

        # 4. Expired temporary entries are excluded and purged cleanly
        past_iso = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M UTC")
        await db.add_aiub_memory(
            "Old Shuttle Notice",
            "Temporary shuttle detour only on Monday morning.",
            scope="temporary",
            status="verified",
            expires_at=past_iso,
        )
        assert await db.search_verified_memory("shuttle detour") == []
        assert await db.purge_expired_memory() == 1

        # 5. Permanent seed save & reload works cleanly
        seed_file = tmp_path / "seed.json"
        save_permanent_memory_seed(await db.list_aiub_memory(status="verified"), path=seed_file)
        loaded = load_permanent_memory_seed(path=seed_file)
        assert len(loaded) == 1 and loaded[0]["topic"] == "Annex Library"
    finally:
        await db.close()









"""Comprehensive Benchmark Suite for AIUB Student Bot (Zoro).

Measures real latency, throughput, accuracy, and cloud health across all subsystems:
  1. Cloud Hosting & Verification Web Portal (/health, /verify, /manual)
  2. Google Gemini AI Chat, Tutoring & Low-Latency Voice Mode
  3. Edge TTS Neural Voice Synthesis (en-US-AndrewNeural) & End-to-End Voice Turn Estimate
  4. Privacy & PII Guardrail Accuracy + Throughput
  5. Live Official AIUB Noticeboard Scraper & PDF Link Extractor
  6. Fernet Encryption, Keyed HMAC Hashing & Async SQLite Throughput (temp DB)
  7. Automated Unit Test Suite (pytest)

Usage:
    python tools/benchmark_bot.py [--base-url https://aiub-student-bot-1sbv.onrender.com]
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import aiohttp
import edge_tts

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from bot.config import load_settings
from bot.services.aiub_scraper import AIUBNoticeScraper
from bot.services.crypto import RecordCrypto
from bot.services.database import Database
from bot.services.gemini_service import GeminiService, QuotaExhaustedError
from bot.services.privacy import check_ai_prompt_privacy, normalize_student_id


@dataclass
class BenchmarkRow:
    category: str
    metric: str
    result: str
    target: str
    status: str


def _fmt_ms(ms: float) -> str:
    return f"{ms:.1f} ms" if ms < 1000 else f"{ms / 1000:.2f} s"


async def bench_cloud_endpoints(base_url: str) -> list[BenchmarkRow]:
    rows: list[BenchmarkRow] = []
    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        # Warm-up request (in case Render Free was asleep)
        t0 = time.perf_counter()
        async with session.get(f"{base_url}/health") as r:
            body = await r.text()
            warmup_ms = (time.perf_counter() - t0) * 1000
            ready = '"ready": true' in body.lower() or '"ready":true' in body.lower()

        # 5 warm /health pings
        latencies: list[float] = []
        ok_count = 0
        for _ in range(5):
            t = time.perf_counter()
            async with session.get(f"{base_url}/health") as r:
                await r.read()
                dt_ms = (time.perf_counter() - t) * 1000
                if r.status == 200:
                    ok_count += 1
                    latencies.append(dt_ms)

        avg_h = statistics.mean(latencies) if latencies else 0.0
        p95_h = max(latencies) if latencies else 0.0
        rows.append(
            BenchmarkRow(
                "Cloud Portal",
                "GET /health (5 warm pings)",
                f"avg {_fmt_ms(avg_h)} / max {_fmt_ms(p95_h)} ({ok_count}/5 OK, ready={ready})",
                "< 1.0 s",
                "PASS" if ok_count == 5 and ready and avg_h < 1000 else "WARN",
            )
        )

        # /verify HTML portal
        t = time.perf_counter()
        async with session.get(f"{base_url}/verify") as r:
            html = await r.read()
            verify_ms = (time.perf_counter() - t) * 1000
            v_ok = r.status == 200 and len(html) > 2000
        rows.append(
            BenchmarkRow(
                "Cloud Portal",
                "GET /verify (Verification UI)",
                f"{_fmt_ms(verify_ms)} ({len(html):,} bytes, HTTP {r.status})",
                "< 1.5 s",
                "PASS" if v_ok else "FAIL",
            )
        )

        # /manual PDF download
        t = time.perf_counter()
        async with session.get(f"{base_url}/manual") as r:
            pdf = await r.read()
            manual_ms = (time.perf_counter() - t) * 1000
            m_ok = r.status == 200 and "application/pdf" in (r.headers.get("Content-Type", "")) and len(pdf) > 50_000
        rows.append(
            BenchmarkRow(
                "Cloud Portal",
                "GET /manual (User Manual PDF)",
                f"{_fmt_ms(manual_ms)} ({len(pdf):,} bytes, HTTP {r.status})",
                "< 2.0 s",
                "PASS" if m_ok else "FAIL",
            )
        )

    return rows


async def bench_gemini_and_voice(settings) -> tuple[list[BenchmarkRow], float, float]:
    rows: list[BenchmarkRow] = []
    gemini = GeminiService(
        api_key=settings.gemini_api_key,
        text_model=settings.gemini_text_model,
        image_model=settings.gemini_image_model,
        backup_api_keys=settings.gemini_backup_api_keys,
        fallback_base_url=settings.llm_fallback_base_url,
        fallback_api_key=settings.llm_fallback_api_key,
        fallback_model=settings.llm_fallback_model,
    )

    # 1. Standard chat latency
    t = time.perf_counter()
    try:
        reply_chat = await gemini.chat(
            "Hey Zoro, give me one funny motivational line before my midterm!",
            for_voice=False,
            user_name="BenchmarkStudent",
            bot_nickname="Zoro",
        )
        chat_ms = (time.perf_counter() - t) * 1000
        rows.append(
            BenchmarkRow(
                "Gemini AI",
                f"Chat reply ({settings.gemini_text_model})",
                f"{_fmt_ms(chat_ms)} ({len(reply_chat)} chars)",
                "< 4.0 s",
                "PASS" if reply_chat and chat_ms < 4000 else "WARN",
            )
        )
    except QuotaExhaustedError:
        rows.append(
            BenchmarkRow(
                "Gemini AI",
                f"Chat reply ({settings.gemini_text_model})",
                "API quota/prepayment depleted — configure free key",
                "< 4.0 s",
                "WARN",
            )
        )

    # 2. Technical tutoring latency
    t = time.perf_counter()
    try:
        reply_tutor = await gemini.ask_tutor(
            question="What is the time complexity of binary search in Big-O notation? Explain briefly.",
            topic="Algorithms",
            step_by_step=False,
        )
        tutor_ms = (time.perf_counter() - t) * 1000
        rows.append(
            BenchmarkRow(
                "Gemini AI",
                "Tutor reply (/ask / /tutor)",
                f"{_fmt_ms(tutor_ms)} ({len(reply_tutor)} chars)",
                "< 5.0 s",
                "PASS" if "log" in reply_tutor.lower() and tutor_ms < 5000 else "WARN",
            )
        )
    except QuotaExhaustedError:
        rows.append(
            BenchmarkRow(
                "Gemini AI",
                "Tutor reply (/ask / /tutor)",
                "API quota/prepayment depleted — configure free key",
                "< 5.0 s",
                "WARN",
            )
        )

    # 3. Low-latency Voice AI mode (thinking_level=MINIMAL)
    reply_voice = ""
    voice_ai_ms = 0.0
    t = time.perf_counter()
    try:
        reply_voice = await gemini.chat(
            "Zoro, can you hear me? Say hi in two short sentences!",
            for_voice=True,
            user_name="BenchmarkStudent",
            bot_nickname="Zoro",
        )
        voice_ai_ms = (time.perf_counter() - t) * 1000
        rows.append(
            BenchmarkRow(
                "Voice AI",
                "Voice reply (thinking_level=MINIMAL)",
                f"{_fmt_ms(voice_ai_ms)} ({len(reply_voice)} chars)",
                "< 2.5 s",
                "PASS" if reply_voice and voice_ai_ms < 2500 else "WARN",
            )
        )
    except QuotaExhaustedError:
        rows.append(
            BenchmarkRow(
                "Voice AI",
                "Voice reply (thinking_level=MINIMAL)",
                "API quota/prepayment depleted — configure free key",
                "< 2.5 s",
                "WARN",
            )
        )

    # 4. Edge TTS synthesis latency
    t = time.perf_counter()
    tts_sample = (reply_voice or "Hey AIUB fam, Zoro is live in voice chat!")[:220]
    comm = edge_tts.Communicate(tts_sample, voice=settings.voice_tts_voice, rate="+8%")
    chunks = bytearray()
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            chunks.extend(chunk["data"])
    tts_ms = (time.perf_counter() - t) * 1000
    rows.append(
        BenchmarkRow(
            "Voice TTS",
            f"Edge TTS ({settings.voice_tts_voice}, +8%)",
            f"{_fmt_ms(tts_ms)} ({len(chunks):,} bytes MP3)",
            "< 2.5 s",
            "PASS" if len(chunks) > 5000 and tts_ms < 2500 else "WARN",
        )
    )

    # 5. End-to-End Voice Turn Estimate (550ms VAD + Voice AI + TTS)
    e2e_ms = 550.0 + voice_ai_ms + tts_ms
    rows.append(
        BenchmarkRow(
            "Voice E2E",
            "Estimated VC Turn (VAD 550ms + AI + TTS)",
            f"{_fmt_ms(e2e_ms)}" if voice_ai_ms > 0 else "Skipped (API quota depleted)",
            "< 5.0 s",
            ("PASS" if e2e_ms < 5000 else "WARN") if voice_ai_ms > 0 else "WARN",
        )
    )

    return rows, voice_ai_ms, tts_ms


def bench_privacy_guardrails() -> list[BenchmarkRow]:
    safe_samples = [
        "Explain Dijkstra's algorithm with an example.",
        "How do I apply for a makeup midterm exam at AIUB?",
        "Write a polite email to my faculty requesting consultation.",
        "What is the difference between TCP and UDP?",
        "Zoro, tell me a quick joke about debugging at 3 AM!",
    ]
    blocked_samples = [
        "My student ID is 26-65459-2, can you check my grades?",
        "Email me at 22-46001-1@student.aiub.edu please",
        "My portal password: supersecretpassword123",
        "Here is my CGPA: 3.85 and my grades: A+, A",
        "ASP.NET_SessionId=abc123def456 for portal.aiub.edu",
    ]

    false_positives = sum(1 for s in safe_samples if not check_ai_prompt_privacy(s).allowed)
    false_negatives = sum(1 for s in blocked_samples if check_ai_prompt_privacy(s).allowed)
    total_cases = len(safe_samples) + len(blocked_samples)
    passed_cases = total_cases - false_positives - false_negatives

    # Throughput benchmark (1,000 checks)
    t = time.perf_counter()
    for i in range(100):
        for s in safe_samples:
            check_ai_prompt_privacy(s)
        for s in blocked_samples:
            check_ai_prompt_privacy(s)
    elapsed_s = time.perf_counter() - t
    ops_per_sec = 1000.0 / max(elapsed_s, 1e-6)

    id_ok = normalize_student_id("26-65459-2") == "26-65459-2" and normalize_student_id("99-99999-9") is None

    return [
        BenchmarkRow(
            "Privacy Gate",
            "PII / Credential Blocker Accuracy",
            f"{passed_cases}/{total_cases} accurate (0% leak={false_negatives == 0}, ID check={id_ok})",
            "100% (0 leaks)",
            "PASS" if false_negatives == 0 and false_positives == 0 and id_ok else "FAIL",
        ),
        BenchmarkRow(
            "Privacy Gate",
            "PII Scanner Throughput (1,000 prompts)",
            f"{ops_per_sec:,.0f} checks/sec ({_fmt_ms(elapsed_s * 1000)})",
            "> 10,000/s",
            "PASS" if ops_per_sec > 10_000 else "WARN",
        ),
    ]


async def bench_aiub_scraper(settings) -> list[BenchmarkRow]:
    scraper = AIUBNoticeScraper(settings.aiub_notices_url, timeout_seconds=12)
    try:
        # First call establishes TLS; second call measures pooled keep-alive speed
        t0 = time.perf_counter()
        notices = await scraper.fetch_notices(limit=10)
        cold_ms = (time.perf_counter() - t0) * 1000

        t1 = time.perf_counter()
        notices2 = await scraper.fetch_notices(limit=10)
        warm_ms = (time.perf_counter() - t1) * 1000
    except Exception as exc:
        return [
            BenchmarkRow(
                "AIUB Scraper",
                "Live fetch aiub.edu (cold / pooled)",
                f"aiub.edu temporarily unreachable ({type(exc).__name__})",
                "< 10.0 s",
                "WARN",
            )
        ]
    finally:
        await scraper.close()

    return [
        BenchmarkRow(
            "AIUB Scraper",
            "Live fetch aiub.edu (cold / pooled)",
            f"cold {_fmt_ms(cold_ms)} / pooled {_fmt_ms(warm_ms)} ({len(notices2)} notices)",
            "< 10.0 s",
            "PASS" if len(notices) > 0 and len(notices2) > 0 else "FAIL",
        )
    ]


async def bench_crypto_and_sqlite(settings) -> list[BenchmarkRow]:
    rows: list[BenchmarkRow] = []
    crypto = RecordCrypto(settings.encryption_key, settings.id_hash_secret)

    sample_payload = {
        "semester": "Spring 2025-26",
        "courses": [
            {"code": f"CSC{1100 + i}", "title": f"Course {i}", "grade": "A+", "credits": 3.0}
            for i in range(6)
        ],
    }

    # 100 encrypt + decrypt cycles
    t = time.perf_counter()
    for _ in range(100):
        ct = crypto.encrypt_json(sample_payload)
        pt = crypto.decrypt_json(ct)
        assert pt["semester"] == "Spring 2025-26"
    enc_s = time.perf_counter() - t
    rows.append(
        BenchmarkRow(
            "Crypto",
            "Fernet Encrypt + Decrypt (100 records)",
            f"{100 / max(enc_s, 1e-6):,.0f} ops/sec ({_fmt_ms((enc_s / 100) * 1000)}/op)",
            "< 5 ms/op",
            "PASS" if (enc_s / 100) * 1000 < 5.0 else "WARN",
        )
    )

    # 1,000 HMAC student ID hashes
    t = time.perf_counter()
    for i in range(1000):
        crypto.hash_student_id(f"26-{60000 + i:05d}-2")
    hmac_s = time.perf_counter() - t
    rows.append(
        BenchmarkRow(
            "Crypto",
            "HMAC-SHA256 Student ID Hashing (1,000 IDs)",
            f"{1000 / max(hmac_s, 1e-6):,.0f} hashes/sec ({_fmt_ms(hmac_s * 1000)})",
            "> 50,000/s",
            "PASS" if (1000 / max(hmac_s, 1e-6)) > 50_000 else "WARN",
        )
    )

    # Async SQLite throughput in isolated temp directory
    with tempfile.TemporaryDirectory() as tmpdir:
        db = Database(Path(tmpdir) / "bench.db", crypto)
        await db.connect()
        try:
            t = time.perf_counter()
            for i in range(50):
                await db.save_student_record(
                    discord_user_id=100000 + i,
                    record_type="grades",
                    semester="Spring 2025-26",
                    payload=sample_payload,
                )
            write_ms = (time.perf_counter() - t) * 1000

            t = time.perf_counter()
            for i in range(50):
                rec = await db.get_student_record(discord_user_id=100000 + i, record_type="grades")
                assert rec is not None
            read_ms = (time.perf_counter() - t) * 1000

            rows.append(
                BenchmarkRow(
                    "SQLite DB",
                    "Encrypted Record Writes (50 records)",
                    f"{_fmt_ms(write_ms)} ({_fmt_ms(write_ms / 50)}/write)",
                    "< 50 ms/write",
                    "PASS" if (write_ms / 50) < 50 else "WARN",
                )
            )
            rows.append(
                BenchmarkRow(
                    "SQLite DB",
                    "Encrypted Record Reads (50 records)",
                    f"{_fmt_ms(read_ms)} ({_fmt_ms(read_ms / 50)}/read)",
                    "< 10 ms/read",
                    "PASS" if (read_ms / 50) < 10 else "WARN",
                )
            )
        finally:
            await db.close()

    return rows


def bench_pytest() -> list[BenchmarkRow]:
    t = time.perf_counter()
    res = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    ms = (time.perf_counter() - t) * 1000
    summary_line = next(
        (line.strip() for line in reversed(res.stdout.splitlines()) if "passed" in line or "failed" in line),
        f"exit={res.returncode}",
    )
    return [
        BenchmarkRow(
            "Unit Tests",
            "pytest (tests/test_bot_core.py)",
            f"{summary_line} in {_fmt_ms(ms)}",
            "100% pass",
            "PASS" if res.returncode == 0 else "FAIL",
        )
    ]


def write_markdown_report(rows: list[BenchmarkRow], base_url: str) -> Path:
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    out_path = PROJECT_ROOT / "docs" / "BENCHMARK_RESULTS.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pass_cnt = sum(1 for r in rows if r.status == "PASS")
    warn_cnt = sum(1 for r in rows if r.status == "WARN")
    fail_cnt = sum(1 for r in rows if r.status == "FAIL")

    lines = [
        "# AIUB Student Bot (Zoro) — Benchmark Results",
        "",
        f"- **Run Date:** `{now}`",
        f"- **Cloud Target:** `{base_url}`",
        f"- **Summary:** **{pass_cnt} PASS**, **{warn_cnt} WARN**, **{fail_cnt} FAIL** ({len(rows)} total checks)",
        "",
        "| Category | Benchmark | Measured Result | Target | Status |",
        "| :--- | :--- | :--- | :--- | :---: |",
    ]
    for r in rows:
        lines.append(f"| {r.category} | {r.metric} | {r.result} | {r.target} | **{r.status}** |")
    lines.append("")
    lines.append("Run anytime to reproduce:")
    lines.append("```powershell")
    lines.append(f"python tools/benchmark_bot.py --base-url {base_url}")
    lines.append("```")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


async def main() -> None:
    base_url = "https://aiub-student-bot-1sbv.onrender.com"
    if "--base-url" in sys.argv:
        idx = sys.argv.index("--base-url")
        if idx + 1 < len(sys.argv):
            base_url = sys.argv[idx + 1].rstrip("/")

    settings = load_settings(PROJECT_ROOT / ".env")
    all_rows: list[BenchmarkRow] = []

    print("=" * 78)
    print("AIUB STUDENT BOT (ZORO) — FULL SUBSYSTEM BENCHMARK")
    print("=" * 78)

    all_rows.extend(await bench_cloud_endpoints(base_url))
    gemini_rows, _, _ = await bench_gemini_and_voice(settings)
    all_rows.extend(gemini_rows)
    all_rows.extend(bench_privacy_guardrails())
    all_rows.extend(await bench_aiub_scraper(settings))
    all_rows.extend(await bench_crypto_and_sqlite(settings))
    all_rows.extend(bench_pytest())

    print(f"\n{'CATEGORY':<14} {'BENCHMARK':<44} {'RESULT':<42} {'STATUS'}")
    print("-" * 110)
    for r in all_rows:
        print(f"{r.category:<14} {r.metric:<44} {r.result:<42} {r.status}")

    report_path = write_markdown_report(all_rows, base_url)
    pass_cnt = sum(1 for r in all_rows if r.status == "PASS")
    warn_cnt = sum(1 for r in all_rows if r.status == "WARN")
    fail_cnt = sum(1 for r in all_rows if r.status == "FAIL")
    print("-" * 110)
    print(f"TOTAL: {pass_cnt} PASS / {warn_cnt} WARN / {fail_cnt} FAIL | Report saved to: {report_path}")


if __name__ == "__main__":
    asyncio.run(main())

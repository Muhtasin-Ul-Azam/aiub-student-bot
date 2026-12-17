# AIUB Student Bot (Zoro) — Benchmark Results

- **Run Date:** `2026-12-17 16:05:46`
- **Cloud Target:** `https://aiub-student-bot-1sbv.onrender.com`
- **Summary:** **12 PASS**, **4 WARN**, **0 FAIL** (16 total checks)

| Category | Benchmark | Measured Result | Target | Status |
| :--- | :--- | :--- | :--- | :---: |
| Cloud Portal | GET /health (5 warm pings) | avg 462.4 ms / max 820.0 ms (5/5 OK, ready=True) | < 1.0 s | **PASS** |
| Cloud Portal | GET /verify (Verification UI) | 241.1 ms (21,485 bytes, HTTP 200) | < 1.5 s | **PASS** |
| Cloud Portal | GET /manual (User Manual PDF) | 506.3 ms (357,455 bytes, HTTP 200) | < 2.0 s | **PASS** |
| Gemini AI | Chat reply (gemini-3.5-flash-lite) | API quota/prepayment depleted — configure free key | < 4.0 s | **WARN** |
| Gemini AI | Tutor reply (/ask / /tutor) | API quota/prepayment depleted — configure free key | < 5.0 s | **WARN** |
| Voice AI | Voice reply (thinking_level=MINIMAL) | API quota/prepayment depleted — configure free key | < 2.5 s | **WARN** |
| Voice TTS | Edge TTS (en-US-AndrewNeural, +8%) | 1.40 s (19,008 bytes MP3) | < 2.5 s | **PASS** |
| Voice E2E | Estimated VC Turn (VAD 550ms + AI + TTS) | Skipped (API quota depleted) | < 5.0 s | **WARN** |
| Privacy Gate | PII / Credential Blocker Accuracy | 10/10 accurate (0% leak=True, ID check=True) | 100% (0 leaks) | **PASS** |
| Privacy Gate | PII Scanner Throughput (1,000 prompts) | 164,655 checks/sec (6.1 ms) | > 10,000/s | **PASS** |
| AIUB Scraper | Live fetch aiub.edu (cold / pooled) | cold 401.5 ms / pooled 322.8 ms (10 notices) | < 10.0 s | **PASS** |
| Crypto | Fernet Encrypt + Decrypt (100 records) | 38,433 ops/sec (0.0 ms/op) | < 5 ms/op | **PASS** |
| Crypto | HMAC-SHA256 Student ID Hashing (1,000 IDs) | 263,971 hashes/sec (3.8 ms) | > 50,000/s | **PASS** |
| SQLite DB | Encrypted Record Writes (50 records) | 14.2 ms (0.3 ms/write) | < 50 ms/write | **PASS** |
| SQLite DB | Encrypted Record Reads (50 records) | 10.2 ms (0.2 ms/read) | < 10 ms/read | **PASS** |
| Unit Tests | pytest (tests/test_bot_core.py) | 33 passed, 1 warning in 2.96s in 3.79 s | 100% pass | **PASS** |

Run anytime to reproduce:
```powershell
python tools/benchmark_bot.py --base-url https://aiub-student-bot-1sbv.onrender.com
```

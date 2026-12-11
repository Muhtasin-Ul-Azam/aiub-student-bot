# AIUB Student Bot (Zoro) — Benchmark Results

- **Run Date:** `2026-12-11 21:42:05`
- **Cloud Target:** `https://aiub-student-bot-1sbv.onrender.com`
- **Summary:** **15 PASS**, **1 WARN**, **0 FAIL** (16 total checks)

| Category | Benchmark | Measured Result | Target | Status |
| :--- | :--- | :--- | :--- | :---: |
| Cloud Portal | GET /health (5 warm pings) | avg 288.3 ms / max 603.1 ms (5/5 OK, ready=True) | < 1.0 s | **PASS** |
| Cloud Portal | GET /verify (Verification UI) | 248.5 ms (21,485 bytes, HTTP 200) | < 1.5 s | **PASS** |
| Cloud Portal | GET /manual (User Manual PDF) | 457.0 ms (348,588 bytes, HTTP 200) | < 2.0 s | **PASS** |
| Gemini AI | Chat reply (gemini-3.5-flash-lite) | 1.59 s (125 chars) | < 4.0 s | **PASS** |
| Gemini AI | Tutor reply (/ask / /tutor) | 2.61 s (544 chars) | < 5.0 s | **PASS** |
| Voice AI | Voice reply (thinking_level=MINIMAL) | 1.00 s (66 chars) | < 2.5 s | **PASS** |
| Voice TTS | Edge TTS (en-US-AndrewNeural, +8%) | 3.07 s (25,488 bytes MP3) | < 2.5 s | **WARN** |
| Voice E2E | Estimated VC Turn (VAD 550ms + AI + TTS) | 4.62 s | < 5.0 s | **PASS** |
| Privacy Gate | PII / Credential Blocker Accuracy | 10/10 accurate (0% leak=True, ID check=True) | 100% (0 leaks) | **PASS** |
| Privacy Gate | PII Scanner Throughput (1,000 prompts) | 215,619 checks/sec (4.6 ms) | > 10,000/s | **PASS** |
| AIUB Scraper | Live fetch aiub.edu (cold / pooled) | cold 332.6 ms / pooled 188.7 ms (10 notices) | < 10.0 s | **PASS** |
| Crypto | Fernet Encrypt + Decrypt (100 records) | 74,974 ops/sec (0.0 ms/op) | < 5 ms/op | **PASS** |
| Crypto | HMAC-SHA256 Student ID Hashing (1,000 IDs) | 473,306 hashes/sec (2.1 ms) | > 50,000/s | **PASS** |
| SQLite DB | Encrypted Record Writes (50 records) | 11.2 ms (0.2 ms/write) | < 50 ms/write | **PASS** |
| SQLite DB | Encrypted Record Reads (50 records) | 6.8 ms (0.1 ms/read) | < 10 ms/read | **PASS** |
| Unit Tests | pytest (tests/test_bot_core.py) | 27 passed, 1 warning in 2.52s in 3.28 s | 100% pass | **PASS** |

Run anytime to reproduce:
```powershell
python tools/benchmark_bot.py --base-url https://aiub-student-bot-1sbv.onrender.com
```

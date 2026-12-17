# AIUB Student Bot (Zoro) — Benchmark Results

- **Run Date:** `2026-12-17 13:14:22`
- **Cloud Target:** `https://aiub-student-bot-1sbv.onrender.com`
- **Summary:** **12 PASS**, **4 WARN**, **0 FAIL** (16 total checks)

| Category | Benchmark | Measured Result | Target | Status |
| :--- | :--- | :--- | :--- | :---: |
| Cloud Portal | GET /health (5 warm pings) | avg 341.9 ms / max 802.9 ms (5/5 OK, ready=True) | < 1.0 s | **PASS** |
| Cloud Portal | GET /verify (Verification UI) | 216.8 ms (21,485 bytes, HTTP 200) | < 1.5 s | **PASS** |
| Cloud Portal | GET /manual (User Manual PDF) | 267.4 ms (350,656 bytes, HTTP 200) | < 2.0 s | **PASS** |
| Gemini AI | Chat reply (gemini-3.5-flash-lite) | API quota/prepayment depleted — configure free key | < 4.0 s | **WARN** |
| Gemini AI | Tutor reply (/ask / /tutor) | API quota/prepayment depleted — configure free key | < 5.0 s | **WARN** |
| Voice AI | Voice reply (thinking_level=MINIMAL) | API quota/prepayment depleted — configure free key | < 2.5 s | **WARN** |
| Voice TTS | Edge TTS (en-US-AndrewNeural, +8%) | 1.10 s (19,008 bytes MP3) | < 2.5 s | **PASS** |
| Voice E2E | Estimated VC Turn (VAD 550ms + AI + TTS) | Skipped (API quota depleted) | < 5.0 s | **WARN** |
| Privacy Gate | PII / Credential Blocker Accuracy | 10/10 accurate (0% leak=True, ID check=True) | 100% (0 leaks) | **PASS** |
| Privacy Gate | PII Scanner Throughput (1,000 prompts) | 156,057 checks/sec (6.4 ms) | > 10,000/s | **PASS** |
| AIUB Scraper | Live fetch aiub.edu (cold / pooled) | cold 1.03 s / pooled 385.1 ms (10 notices) | < 10.0 s | **PASS** |
| Crypto | Fernet Encrypt + Decrypt (100 records) | 53,093 ops/sec (0.0 ms/op) | < 5 ms/op | **PASS** |
| Crypto | HMAC-SHA256 Student ID Hashing (1,000 IDs) | 335,593 hashes/sec (3.0 ms) | > 50,000/s | **PASS** |
| SQLite DB | Encrypted Record Writes (50 records) | 13.2 ms (0.3 ms/write) | < 50 ms/write | **PASS** |
| SQLite DB | Encrypted Record Reads (50 records) | 10.3 ms (0.2 ms/read) | < 10 ms/read | **PASS** |
| Unit Tests | pytest (tests/test_bot_core.py) | 33 passed, 1 warning in 2.81s in 3.60 s | 100% pass | **PASS** |

Run anytime to reproduce:
```powershell
python tools/benchmark_bot.py --base-url https://aiub-student-bot-1sbv.onrender.com
```

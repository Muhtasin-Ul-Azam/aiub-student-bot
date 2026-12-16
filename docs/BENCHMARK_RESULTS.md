# AIUB Student Bot (Zoro) — Benchmark Results

- **Run Date:** `2026-12-16 12:15:57`
- **Cloud Target:** `https://aiub-student-bot-1sbv.onrender.com`
- **Summary:** **14 PASS**, **2 WARN**, **0 FAIL** (16 total checks)

| Category | Benchmark | Measured Result | Target | Status |
| :--- | :--- | :--- | :--- | :---: |
| Cloud Portal | GET /health (5 warm pings) | avg 210.8 ms / max 221.6 ms (5/5 OK, ready=True) | < 1.0 s | **PASS** |
| Cloud Portal | GET /verify (Verification UI) | 217.4 ms (21,485 bytes, HTTP 200) | < 1.5 s | **PASS** |
| Cloud Portal | GET /manual (User Manual PDF) | 469.1 ms (350,656 bytes, HTTP 200) | < 2.0 s | **PASS** |
| Gemini AI | Chat reply (gemini-3.5-flash-lite) | 25.32 s (172 chars) | < 4.0 s | **WARN** |
| Gemini AI | Tutor reply (/ask / /tutor) | 2.48 s (469 chars) | < 5.0 s | **PASS** |
| Voice AI | Voice reply (thinking_level=MINIMAL) | 827.6 ms (82 chars) | < 2.5 s | **PASS** |
| Voice TTS | Edge TTS (en-US-AndrewNeural, +8%) | 1.27 s (29,520 bytes MP3) | < 2.5 s | **PASS** |
| Voice E2E | Estimated VC Turn (VAD 550ms + AI + TTS) | 2.65 s | < 5.0 s | **PASS** |
| Privacy Gate | PII / Credential Blocker Accuracy | 10/10 accurate (0% leak=True, ID check=True) | 100% (0 leaks) | **PASS** |
| Privacy Gate | PII Scanner Throughput (1,000 prompts) | 227,505 checks/sec (4.4 ms) | > 10,000/s | **PASS** |
| AIUB Scraper | Live fetch aiub.edu (cold / pooled) | aiub.edu temporarily unreachable (ClientResponseError) | < 10.0 s | **WARN** |
| Crypto | Fernet Encrypt + Decrypt (100 records) | 44,028 ops/sec (0.0 ms/op) | < 5 ms/op | **PASS** |
| Crypto | HMAC-SHA256 Student ID Hashing (1,000 IDs) | 473,911 hashes/sec (2.1 ms) | > 50,000/s | **PASS** |
| SQLite DB | Encrypted Record Writes (50 records) | 9.4 ms (0.2 ms/write) | < 50 ms/write | **PASS** |
| SQLite DB | Encrypted Record Reads (50 records) | 5.6 ms (0.1 ms/read) | < 10 ms/read | **PASS** |
| Unit Tests | pytest (tests/test_bot_core.py) | 30 passed, 1 warning in 2.34s in 3.04 s | 100% pass | **PASS** |

Run anytime to reproduce:
```powershell
python tools/benchmark_bot.py --base-url https://aiub-student-bot-1sbv.onrender.com
```

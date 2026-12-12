# AIUB Student Bot (Zoro) — Benchmark Results

- **Run Date:** `2026-12-12 14:18:51`
- **Cloud Target:** `https://aiub-student-bot-1sbv.onrender.com`
- **Summary:** **13 PASS**, **3 WARN**, **0 FAIL** (16 total checks)

| Category | Benchmark | Measured Result | Target | Status |
| :--- | :--- | :--- | :--- | :---: |
| Cloud Portal | GET /health (5 warm pings) | avg 412.0 ms / max 684.1 ms (5/5 OK, ready=True) | < 1.0 s | **PASS** |
| Cloud Portal | GET /verify (Verification UI) | 437.4 ms (21,485 bytes, HTTP 200) | < 1.5 s | **PASS** |
| Cloud Portal | GET /manual (User Manual PDF) | 1.24 s (350,788 bytes, HTTP 200) | < 2.0 s | **PASS** |
| Gemini AI | Chat reply (gemini-3.5-flash-lite) | 15.82 s (107 chars) | < 4.0 s | **WARN** |
| Gemini AI | Tutor reply (/ask / /tutor) | 1.42 s (525 chars) | < 5.0 s | **PASS** |
| Voice AI | Voice reply (thinking_level=MINIMAL) | 673.9 ms (86 chars) | < 2.5 s | **PASS** |
| Voice TTS | Edge TTS (en-US-AndrewNeural, +8%) | 2.89 s (29,088 bytes MP3) | < 2.5 s | **WARN** |
| Voice E2E | Estimated VC Turn (VAD 550ms + AI + TTS) | 4.11 s | < 5.0 s | **PASS** |
| Privacy Gate | PII / Credential Blocker Accuracy | 10/10 accurate (0% leak=True, ID check=True) | 100% (0 leaks) | **PASS** |
| Privacy Gate | PII Scanner Throughput (1,000 prompts) | 190,233 checks/sec (5.3 ms) | > 10,000/s | **PASS** |
| AIUB Scraper | Live fetch aiub.edu (cold / pooled) | aiub.edu temporarily unreachable (TimeoutError) | < 10.0 s | **WARN** |
| Crypto | Fernet Encrypt + Decrypt (100 records) | 24,452 ops/sec (0.0 ms/op) | < 5 ms/op | **PASS** |
| Crypto | HMAC-SHA256 Student ID Hashing (1,000 IDs) | 245,712 hashes/sec (4.1 ms) | > 50,000/s | **PASS** |
| SQLite DB | Encrypted Record Writes (50 records) | 16.3 ms (0.3 ms/write) | < 50 ms/write | **PASS** |
| SQLite DB | Encrypted Record Reads (50 records) | 11.6 ms (0.2 ms/read) | < 10 ms/read | **PASS** |
| Unit Tests | pytest (tests/test_bot_core.py) | 29 passed, 1 warning in 3.01s in 3.99 s | 100% pass | **PASS** |

Run anytime to reproduce:
```powershell
python tools/benchmark_bot.py --base-url https://aiub-student-bot-1sbv.onrender.com
```

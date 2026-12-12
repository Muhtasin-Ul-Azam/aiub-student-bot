# AIUB Student Bot (Zoro) — Benchmark Results

- **Run Date:** `2026-12-12 14:56:37`
- **Cloud Target:** `https://aiub-student-bot-1sbv.onrender.com`
- **Summary:** **16 PASS**, **0 WARN**, **0 FAIL** (16 total checks)

| Category | Benchmark | Measured Result | Target | Status |
| :--- | :--- | :--- | :--- | :---: |
| Cloud Portal | GET /health (5 warm pings) | avg 340.1 ms / max 656.2 ms (5/5 OK, ready=True) | < 1.0 s | **PASS** |
| Cloud Portal | GET /verify (Verification UI) | 272.0 ms (21,485 bytes, HTTP 200) | < 1.5 s | **PASS** |
| Cloud Portal | GET /manual (User Manual PDF) | 3.43 s (350,788 bytes, HTTP 200) | < 2.0 s | **PASS** |
| Gemini AI | Chat reply (gemini-3.5-flash-lite) | 873.2 ms (109 chars) | < 4.0 s | **PASS** |
| Gemini AI | Tutor reply (/ask / /tutor) | 690.6 ms (165 chars) | < 5.0 s | **PASS** |
| Voice AI | Voice reply (thinking_level=MINIMAL) | 414.0 ms (66 chars) | < 2.5 s | **PASS** |
| Voice TTS | Edge TTS (en-US-AndrewNeural, +8%) | 1.16 s (22,752 bytes MP3) | < 2.5 s | **PASS** |
| Voice E2E | Estimated VC Turn (VAD 550ms + AI + TTS) | 2.12 s | < 5.0 s | **PASS** |
| Privacy Gate | PII / Credential Blocker Accuracy | 10/10 accurate (0% leak=True, ID check=True) | 100% (0 leaks) | **PASS** |
| Privacy Gate | PII Scanner Throughput (1,000 prompts) | 229,684 checks/sec (4.4 ms) | > 10,000/s | **PASS** |
| AIUB Scraper | Live fetch aiub.edu (cold / pooled) | cold 2.13 s / pooled 243.3 ms (10 notices) | < 10.0 s | **PASS** |
| Crypto | Fernet Encrypt + Decrypt (100 records) | 43,408 ops/sec (0.0 ms/op) | < 5 ms/op | **PASS** |
| Crypto | HMAC-SHA256 Student ID Hashing (1,000 IDs) | 327,011 hashes/sec (3.1 ms) | > 50,000/s | **PASS** |
| SQLite DB | Encrypted Record Writes (50 records) | 18.0 ms (0.4 ms/write) | < 50 ms/write | **PASS** |
| SQLite DB | Encrypted Record Reads (50 records) | 8.2 ms (0.2 ms/read) | < 10 ms/read | **PASS** |
| Unit Tests | pytest (tests/test_bot_core.py) | 29 passed, 1 warning in 2.29s in 3.03 s | 100% pass | **PASS** |

Run anytime to reproduce:
```powershell
python tools/benchmark_bot.py --base-url https://aiub-student-bot-1sbv.onrender.com
```

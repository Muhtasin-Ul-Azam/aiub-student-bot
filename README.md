<div align="center">

<img src="assets/aiub_logo.png" alt="AIUB Student Bot Logo" width="110" />

# AIUB Student Bot (`Zoro`)

**The 24/7 Discord companion built for students across all faculties of American International University-Bangladesh (AIUB).**

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![discord.py](https://img.shields.io/badge/discord.py-2.6%2B-5865F2?logo=discord&logoColor=white)](https://discordpy.readthedocs.io/)
[![Docker Ready](https://img.shields.io/badge/Docker-Render%20Free%20Tier-2496ED?logo=docker&logoColor=white)](Dockerfile)
[![Tests](https://img.shields.io/badge/Tests-16%2F16%20Passing-16a34a)](tests/test_bot_core.py)

[Invite Bot to Your Server](https://discord.com/oauth2/authorize?client_id=1580626308898230455&permissions=275216715792&integration_type=0&scope=bot+applications.commands) &bull;
[Verification Portal](https://aiub-student-bot-1sbv.onrender.com/verify) &bull;
[User Manual (PDF)](https://aiub-student-bot-1sbv.onrender.com/manual) &bull;
[Top.gg Page](https://top.gg/bot/1580626308898230455)

</div>

---

## Overview

**AIUB Student Bot** (global wake-word nickname: **`Zoro`**, Bot ID: `1580626308898230455`) combines an AI study partner, low-latency Discord voice companion, official `aiub.edu` noticeboard monitor (with direct PDF links), private encrypted student records, verified exam seat-plan lookups, and a **100% automatic 24/7 AIUB student verification web portal**.

It is hosted 24/7 on **Render's Free Tier (\$0/month)** in Docker so it stays online even when your local PC is turned off.

---

## Key Features

### 1. 24/7 Automatic AIUB Student Verification Portal (`/verify`, `/verify-status`, `/setup-verification`)
- **Zero Manual Approval Wait:** Students verify themselves automatically 24/7 — no admin needs to be online.
- **Multi-Step Verification Flow:**
  1. Sign in with Discord OAuth2 (`identify` + `guilds.join`).
  2. Enter official AIUB Student ID (`XX-XXXXX-X`) and attach front & back photos of the AIUB Student ID card (checked for clarity/orientation locally in the browser).
  3. Receive a 6-digit OTP strictly at `<XX-XXXXX-X>@student.aiub.edu` (includes built-in Outlook **Junk Email** / **Other** tab guidance).
  4. Instant server admission, `Verified AIUB Student` role assignment, immediate purge of temporary blobs, and a congratulatory email to `@student.aiub.edu`.
- **Multi-Server Support:** Every server gets its own `?guild_id=<SERVER_ID>` verification link via `/setup-verification`, and already-verified students can sync their role in any new server with `/verify-status`.

### 2. Humorous, Student-Friendly AI Chat & Global Wake-Word (`Zoro`)
- **DM Inbox + Server Channels:** Students can DM the bot directly or talk in any permitted server channel by saying **`Zoro`**, mentioning `@AIUB Student Bot`, or replying to its messages.
- **Creator-Only Global Nickname (`/nickname`):** Only the bot creator can change the global nickname; it automatically syncs across all servers and DMs (and seeds `DEFAULT_BOT_NICKNAME=Zoro` across cloud restarts).
- **Powered by Google Gemini:** Uses `gemini-3.5-flash-lite` with automatic failover to `gemini-3.5-flash` and `gemini-3.1-flash-lite` on `404/429/500/503`.

### 3. Low-Latency Voice Chat & Live VC Microphone (`/voice-join`, `/voice-chat`, `/voice-leave`, `/voice-test`)
- **Talk Live in VC:** Join any Discord Voice Channel, run `/voice-join`, and say *"Zoro, can you hear me?"* — custom `LiveVoiceReceiver` handles AEAD + Discord DAVE E2EE decryption, DAVE SSRC auto-discovery, and `0.55s` VAD.
- **Fast Neural Speech:** Uses `edge-tts` (`en-US-AndrewNeural`, `rate="+8%"`) with pinned `davey 0.1.7` + `PyNaCl` for reliable, crisp playback.

### 4. Official AIUB Noticeboard Monitor, Direct PDFs & Knowledge Base
- **10-Minute Live Polling:** Scrapes `https://www.aiub.edu/category/notices`, extracts direct PDF links (`<a>`, `<iframe>`, `<embed>`, `<object>`), and broadcasts new notices to subscribed server sections (`/setup-aiub-section`, `/notices-subscribe`) and opted-in DM inboxes (`/dm-notices`).
- **AIUB Knowledge Base & Applications Directory:** Crawls 12 core `aiub.edu` pages into SQLite (`/aiub-sync`) and provides a searchable campus applications & forms directory (`/applications`).

### 5. AI Tutoring, Faculty Email Drafts & Event Banners
- **`/ask` & `/tutor`:** Step-by-step explanations for CSE, EEE, Engineering, BBA, FASS, Math, and general coursework.
- **`/email`:** Structured academic email drafts (makeup exams, consultations, absence notices, grade reviews, thesis/internship inquiries) using safe `[Your Full Name]` and `[Your AIUB Student ID]` placeholders.
- **`/banner`:** Generates club/event graphics via `GEMINI_IMAGE_MODEL` with separate per-student daily quotas and automatic quota refund on failure.

### 6. Private Encrypted Grades, Class Schedules & Exam Seat Plans
- **`/import-grades`, `/import-schedule`, `/grades`, `/schedule`, `/delete-my-data`:** Students export their own reports from `portal.aiub.edu` (PDF, `.xlsx`, `.csv`, `.json`). Parsed in memory, raw files never saved to disk, Fernet-encrypted at rest only if opted in, always ephemeral, and erasable anytime.
- **`/verify-id`, `/seat`, `/seat-upload`, `/seat-plans`, `/seat-approve`, `/seat-delete`:** Verified students see only their own exam room, building, date, time slot, and seat number in a private reply. Ambiguous rows, CR uploads, and conflicting revisions require admin approval.

---

## Complete Command Reference

| Command | Category | Description |
| :--- | :--- | :--- |
| `/help` | General | Interactive command guide and quick links |
| `/ask`, `/tutor` | AI Study | Ask questions or get step-by-step tutoring |
| `/email` | Academic | Generate polite faculty email drafts with privacy placeholders |
| `/banner` | Creative | Generate event/club banners (daily quota per student) |
| `/notices`, `/applications` | AIUB Info | Latest official AIUB notices (with PDFs) & campus applications |
| `/dm-notices` | AIUB Info | Toggle automatic AIUB notice alerts in your DM inbox |
| `/setup-aiub-section`, `/notices-subscribe` | Admin | Create dedicated AIUB notice channel or subscribe a channel |
| `/notices-test-broadcast`, `/aiub-sync` | Admin | Broadcast latest notice or refresh AIUB Knowledge Base |
| `/voice-join`, `/voice-leave` | Voice | Join or leave your current Voice Channel |
| `/voice-chat`, `/voice-talk`, `/voice-test` | Voice | Converse in VC or test voice audio playback |
| `/chat-channel`, `/chat-reset` | Chat | Configure server chat channel or reset chat memory |
| `/verify-status`, `/setup-verification` | Verification | Sync `Verified AIUB Student` role or set up server gate |
| `/verify-id`, `/seat` | Exams | Link your AIUB ID privately and look up your exam seat |
| `/seat-upload`, `/seat-plans`, `/seat-approve`, `/seat-delete` | Admin / CR | Upload, review, approve, or delete exam seat plans |
| `/import-grades`, `/grades` | Records | Import and privately view Fernet-encrypted grades |
| `/import-schedule`, `/schedule` | Records | Import and privately view Fernet-encrypted class routine |
| `/delete-my-data` | Privacy | Permanently erase all your saved student records |
| `/report-bug` | Support | Report an issue directly to the bot creator |
| `/nickname` | Creator | Change the global wake-word nickname across all servers & DMs |

---

## Project Architecture

```text
aiub-student-bot/
├── assets/
│   └── aiub_logo.png                    # Official AIUB logo (bot avatar, favicon, PDF manual)
├── bot/
│   ├── branding.py                      # Unified embed styling & Discord CDN logo helper
│   ├── config.py                        # Typed .env settings loader
│   ├── main.py                          # AIUBStudentBot subclass, cog loader & startup sync
│   ├── cogs/
│   │   ├── ai_tutor.py                  # /ask, /tutor
│   │   ├── banner.py                    # /banner
│   │   ├── chat.py                      # DM/server chat, Zoro wake-word, /nickname, /report-bug
│   │   ├── email_helper.py              # /email
│   │   ├── exam_seats.py                # /seat, /seat-upload, /seat-plans, /seat-approve, /seat-delete
│   │   ├── help.py                      # /help
│   │   ├── notices.py                   # /notices, /notices-subscribe, /setup-aiub-section, /dm-notices, /applications
│   │   ├── student_records.py           # /verify-id, /import-grades, /import-schedule, /grades, /schedule, /delete-my-data
│   │   ├── verification.py              # /setup-verification, /verify-status
│   │   └── voice.py                     # /voice-join, /voice-leave, /voice-chat, /voice-talk, /voice-test
│   ├── services/
│   │   ├── aiub_knowledge.py            # Official aiub.edu knowledge crawler
│   │   ├── aiub_scraper.py              # Official AIUB noticeboard & PDF link extractor
│   │   ├── crypto.py                    # Fernet encryption & keyed HMAC student ID hashing
│   │   ├── database.py                  # Async SQLite persistence layer
│   │   ├── email_sender.py              # Gmail SMTP sender for @student.aiub.edu OTP & welcome emails
│   │   ├── gemini_service.py            # Gemini text/image client with multi-model failover & PII gate
│   │   ├── owner_notifier.py            # Automatic creator DM error & bug alerting
│   │   ├── parsers.py                   # In-memory PDF, Excel (.xlsx), CSV, JSON parsers
│   │   ├── privacy.py                   # Student ID validation & PII/credential blocker
│   │   ├── verify_portal.py             # aiohttp web portal (/verify, /review, /manual, /health, OAuth2)
│   │   └── voice_receiver.py            # Custom AEAD + DAVE E2EE live Discord VC microphone receiver
│   └── web/
│       ├── verify.html                  # 24/7 automatic AIUB student verification web UI
│       └── review.html                  # Creator zero-knowledge private review UI
├── docs/
│   └── AIUB_Student_Bot_User_Manual.pdf # Official printable User Manual PDF
├── tools/
│   └── generate_user_manual.py          # Reproducible User Manual PDF generator
├── tests/
│   └── test_bot_core.py                 # Automated unit & integration tests (16 tests)
├── Dockerfile                           # Production container (Python 3.12 + FFmpeg + libopus)
├── render.yaml                          # Render Free Tier deployment blueprint
├── HOSTING.md                           # Step-by-step free 24/7 cloud hosting guide
├── .env.example
├── requirements.txt
└── run.py
```

---

## User Manual PDF

The official User Manual is maintained inside this repository at [`docs/AIUB_Student_Bot_User_Manual.pdf`](docs/AIUB_Student_Bot_User_Manual.pdf) and served live at:
- **Direct Live PDF:** [https://aiub-student-bot-1sbv.onrender.com/manual](https://aiub-student-bot-1sbv.onrender.com/manual)

Whenever features or commands are updated, regenerate the PDF with:
```powershell
python tools/generate_user_manual.py https://aiub-student-bot-1sbv.onrender.com
```

---

## Local Setup & Testing (Windows PowerShell)

```powershell
git clone https://github.com/Muhtasin-Ul-Azam/aiub-student-bot.git
cd aiub-student-bot
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Fill in your credentials in .env (never commit .env!)
python run.py
```

Run the automated test suite and full subsystem benchmark:
```powershell
pytest -v
python tools/benchmark_bot.py --base-url https://aiub-student-bot-1sbv.onrender.com
```
Latest measured numbers (cloud portal, Gemini AI, voice E2E, privacy gate, AIUB scraper, crypto, SQLite): [`docs/BENCHMARK_RESULTS.md`](docs/BENCHMARK_RESULTS.md).

---

## Free 24/7 Cloud Hosting (Render Free Tier)

See [`HOSTING.md`](HOSTING.md) for the full deployment guide. The included [`Dockerfile`](Dockerfile) installs Python 3.12, `ffmpeg`, and `libopus0` and serves both the Discord bot and the `/verify`, `/manual`, and `/health` web endpoints in one container.

> **Tip for Render Free Tier:** Set up a free 10-minute HTTP monitor (e.g., via UptimeRobot or cron-job.org) pointing to `https://aiub-student-bot-1sbv.onrender.com/health` so Render's free web service stays awake 24/7.

---

## Privacy & Security Guarantees

- **No Portal Credentials:** Never asks for or accepts AIUB Portal passwords or session cookies.
- **No PII to Gemini AI:** Student IDs (`XX-XXXXX-X`), `@student.aiub.edu` emails, grades, schedules, and credentials are blocked before any Gemini API call.
- **Encrypted & Opt-In Storage:** Student records are parsed in memory, Fernet-encrypted at rest only when opted in, visible only to the requesting user (`ephemeral=True`), and erasable anytime with `/delete-my-data`.
- **Automatic Creator Alerting:** Unhandled errors and `/report-bug` submissions notify the creator immediately via DM.

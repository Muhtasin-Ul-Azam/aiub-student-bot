<div align="center">

<img src="assets/aiub_logo.png" alt="AIUB Student Bot Logo" width="110" />

# AIUB Student Bot

**A 24/7 academic Discord assistant built for students across all faculties of American International University-Bangladesh (AIUB).**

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
- **Server-Wide `#rules` Security Gate:** On every connected server, AIUB Student Bot automatically connects its interactive verification gate (with **Verify AIUB Student ID** and **I Verified — Unlock Server** buttons) to the server's `#rules` section and locks all other channels and categories behind the `Verified AIUB Student` role for both new and existing unverified members. Already-verified students can unlock any new server instantly via the `#rules` button or `/verify-status`.

### 2. Multilingual Conversational & Academic Support
- **Direct Messages & Server Channels:** Students can message the bot directly or invoke it in permitted server channels using its global wake-word nickname (`Zoro`), `@AIUB Student Bot`, or replies.
- **Adaptive Situational Personas:** Automatically reads the context of each conversation — shifting into a **calm, mature counselor and empathetic listener** when a student shares life stress, burnout, or personal struggles, a **structured academic mentor/teacher** for coursework and exam guidance, or a **relaxed campus companion** for everyday conversation.
- **Language Matching & Live Clock Awareness:** Automatically responds in **English** or **Bangla (বাংলা)** (including Romanized Bengali, with native Bangla TTS in voice channels), maintains real-time **Bangladesh (`BST, UTC+6`)** and **Global (`UTC`)** date/time awareness, and adapts response length to the complexity of each question.
- **Multi-Provider AI Resilience:** Supports automatic model fallback (`gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` → `gemini-3.5-flash`), multi-key Gemini rotation (`GEMINI_API_KEYS`) with 10-minute `402` cooldown, optional OpenAI-compatible backup providers (`LLM_FALLBACK_*`), built-in zero-key free cloud LLM failover, and local Verified AIUB Memory cache fallback.

### 3. Low-Latency Voice Chat & Live VC Microphone (`/voice-join`, `/voice-chat`, `/voice-leave`)
- **Talk Live in VC:** Join any Discord Voice Channel, run `/voice-join`, and say *"Zoro, can you hear me?"* — custom `LiveVoiceReceiver` handles AEAD + Discord DAVE E2EE decryption, DAVE SSRC auto-discovery, and `0.55s` VAD.
- **Fast Neural Speech:** Uses `edge-tts` (`en-US-AndrewNeural`, `rate="+8%"`) with pinned `davey 0.1.7` + `PyNaCl` for reliable, crisp playback.

### 4. Official AIUB Notices, Live News & Events, Direct PDF-to-DM & Knowledge Base
- **24/7 Real-Time Monitoring & Multi-Endpoint Failover:** Polls `https://www.aiub.edu/category/notices` every **60 seconds** (with IPv4-only clean connections, automatic 3-endpoint failover, adaptive outage backoff, and restart-resilient `#aiub-notices` history checks) plus `https://www.aiub.edu/category/news-events`. Each notice card includes a **Details** link button and a persistent **Select a PDF to send to your DM** dropdown that delivers actual `.pdf` attachments directly to the student's Discord DM inbox, automatically broadcasting new notices immediately to every connected server's `#aiub-notices` and every user's DM inbox (`/dm-notices`).
- **Full AIUB Cross-Department Knowledge Base & Applications Directory:** Concurrently crawls **50 official `aiub.edu` pages** across all 5 faculties (**FST, FE, FBA, FASS, FHLS**), every undergraduate & graduate curriculum and course catalog, latest News & Events, faculty directories, admission policies, and scholarships into SQLite with keyword-windowed RAG retrieval, plus `/news` and `/applications`.
- **Verified AIUB Memory & Cache System (`/remember`, `/memory-search`):** Stores both temporary (7-day / 30-day expiring cache) and permanent AIUB facts verified through a strict multi-tier pipeline (privacy guardrail, quality/duplicate screening, and official `aiub.edu` cross-checking or creator/admin approval before serving to students).

### 5. AI Tutoring, Department Guided Learning Hubs & Faculty Email Drafts
- **Department & Course Guided Learning Sections (1,320 Courses):** Server administrators can permit or revoke individual course sections across all **16 AIUB departments and all 5 faculties** (`FST`, `FE`, `FBA`, `FASS`, `FHLS` — **1,320 official AIUB courses**). Each course channel includes a pinned interactive **Guided Learning Hub** (Course Roadmap, Guided Lesson, Practice Quiz, and Ask a Doubt) locked behind `Verified AIUB Student`.
- **`/ask` & `/tutor`:** Step-by-step explanations for CSE, EEE, Engineering, BBA, FASS, FHLS, Math, and general coursework.
- **`/email`:** Structured academic email drafts (makeup exams, consultations, absence notices, grade reviews, thesis/internship inquiries) using safe `[Your Full Name]` and `[Your AIUB Student ID]` placeholders.

### 6. Interactive Weekly Routine Builder (PNG Image), Private Records & Exam Seat Plans
- **`/routine`, `/routine-add`, `/routine-remove`, `/schedule`:** Interactive Discord button/modal builder — click **➕ Add Course** for each class & time, then click **✅ OK — Get Routine Image** to generate a crisp, downloadable AIUB-branded **PNG timetable image** (with chronological sorting, clash detection, and Fernet-encrypted private storage).
- **`/import-grades`, `/import-schedule`, `/grades`, `/delete-my-data`:** Optionally import exported reports from `portal.aiub.edu` (PDF, `.xlsx`, `.csv`, `.json`). Parsed in memory, raw files never saved to disk, Fernet-encrypted at rest only if opted in, always ephemeral, and erasable anytime.
- **`/verify-id`, `/seat`, `/seat-upload`, `/seat-plans`, `/seat-approve`, `/seat-delete`:** Verified students see only their own exam room, building, date, time slot, and seat number in a private reply. Ambiguous rows, CR uploads, and conflicting revisions require admin approval.

---

## Student Command Reference (23 Core Commands)

| Command | Category | Description |
| :--- | :--- | :--- |
| `/help` | General | Interactive command guide and live User Manual PDF link |
| `/ask`, `/tutor` | AI Study | Ask questions or get step-by-step tutoring |
| `/email` | Academic | Generate polite faculty email drafts with privacy placeholders |
| `/notices`, `/news`, `/applications` | AIUB Info | Latest official AIUB notices (with PDFs), News & Events & campus applications |
| `/dm-notices` | AIUB Info | Toggle automatic AIUB notice alerts in your DM inbox |
| `/remember`, `/memory-search` | AIUB Memory | Submit and search fact-checked temporary or permanent AIUB memory |
| `/voice-join`, `/voice-chat`, `/voice-leave` | Voice | Join/leave VC or type-to-speak with Zoro in voice |
| `/chat-reset` | Chat | Reset your personal chat memory with Zoro |
| `/verify-status` | Verification | Sync your `Verified AIUB Student` role |
| `/verify-id`, `/seat` | Exams | Link your AIUB ID privately and look up your exam seat |
| `/import-grades`, `/grades` | Records | Import and privately view Fernet-encrypted grades |
| `/routine` | Routine | Interactive Weekly Routine Builder (Add Courses → **OK** → **PNG image**) |
| `/routine-add`, `/routine-remove` | Routine | Quick slash shortcuts to add/remove a class slot (with clash detection) |
| `/import-schedule`, `/schedule` | Records | Import or privately view your organized weekly timetable |
| `/delete-my-data` | Privacy | Permanently erase all your saved student records |
| `/report-bug` | Support | Report an issue directly to the bot creator |

> **Creator & Server Admin Controls:** Internal creator-only commands, server setup controls, deployment operations, and release checklists are kept hidden from regular students and documented privately in [`docs/CREATOR_INTERNAL.md`](docs/CREATOR_INTERNAL.md).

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
│   │   ├── chat.py                      # DM/server chat, Zoro wake-word, /nickname, /report-bug
│   │   ├── email_helper.py              # /email
│   │   ├── exam_seats.py                # /seat, /seat-upload, /seat-plans, /seat-approve, /seat-delete
│   │   ├── help.py                      # /help
│   │   ├── memory.py                    # /remember, /memory-search & verification queue
│   │   ├── notices.py                   # /notices, /news, /dm-notices, /applications
│   │   ├── student_records.py           # /verify-id, /import-grades, /import-schedule, /grades, /schedule, /delete-my-data
│   │   ├── verification.py              # /setup-verification, /verify-status
│   │   └── voice.py                     # /voice-join, /voice-leave, /voice-chat, /voice-talk, /voice-test
│   ├── services/
│   │   ├── aiub_knowledge.py            # Official aiub.edu knowledge crawler
│   │   ├── aiub_scraper.py              # Official AIUB noticeboard & PDF link extractor
│   │   ├── crypto.py                    # Fernet encryption & keyed HMAC student ID hashing
│   │   ├── database.py                  # Async SQLite persistence layer
│   │   ├── email_sender.py              # Gmail SMTP sender for @student.aiub.edu OTP & welcome emails
│   │   ├── gemini_service.py            # Multi-key Gemini + OpenAI fallback & PII gate
│   │   ├── memory_verifier.py           # Strict 3-tier AIUB fact verification & seed persistence
│   │   ├── owner_notifier.py            # Automatic creator DM alerting & recovery notices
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

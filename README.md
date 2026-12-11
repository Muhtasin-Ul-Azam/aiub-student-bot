# AIUB Student Bot

A modular Python (`discord.py`) slash-command, DM/chat, and voice-enabled Discord bot built for students of **American International University-Bangladesh (AIUB)**.

## Features

- **AI Conversation & Step-by-Step CSE/Math Tutoring (`/ask`, `/tutor`)** — Powered by Google Gemini (`GEMINI_TEXT_MODEL`, default `gemini-2.5-flash`). Automatically blocks student IDs, grades, personal schedules, and portal credentials from ever being sent to Gemini.
- **Banner & Event Graphic Generation (`/banner`)** — Powered by configurable Gemini image models (`GEMINI_IMAGE_MODEL`, e.g., `imagen-3.0-generate-002` or `gemini-2.5-flash-image`) with a separate per-student daily usage limit (`IMAGE_GEN_DAILY_LIMIT`).
- **Faculty Email Drafts (`/email`)** — Private, structured email drafts for makeup exams, consultations, absence notices, grade review inquiries, and thesis/internship requests, using `[Your Full Name]` and `[Your AIUB Student ID]` placeholders.
- **Official AIUB Noticeboard Monitor & Applications Finder (`/notices`, `/notices-subscribe`, `/applications`)** — Polls `aiub.edu` for new notices, optionally posts updates to an announcement channel, auto-imports official online exam seat plans when reliably parseable, and provides a searchable directory of AIUB forms and portal workflows.
- **Private Encrypted Grades & Class Schedules (`/import-grades`, `/import-schedule`, `/grades`, `/schedule`, `/delete-my-data`)** — Students export their own reports from the official AIUB Portal (`portal.aiub.edu`) or enter them manually. Uploads are parsed locally in memory and never saved as raw files. Parsed records are saved **only if the student opts in**, encrypted at rest with Fernet, shown only to the requesting student (`ephemeral=True`), labeled with semester and last import date, and deletable at any time.
- **Verified Exam Seat Plan Lookup (`/verify-id`, `/seat`, `/seat-upload`, `/seat-plans`, `/seat-approve`)** — Shows each verified student only their own exam assignments (course, date, time slot, building, room, and seat number only when officially listed) in a private reply, with links to the official notice or Exam Control Room guidance when no match exists. Ambiguous rows, CR uploads, and conflicting revisions require Admin approval before publishing.

## Project Structure

```text
aiub-student-bot/
├── bot/
│   ├── config.py                  # Typed .env settings loader
│   ├── main.py                    # Bot subclass & cog loader
│   ├── cogs/
│   │   ├── ai_tutor.py            # /ask, /tutor
│   │   ├── banner.py              # /banner (with daily usage limit)
│   │   ├── email_helper.py        # /email
│   │   ├── exam_seats.py          # /seat, /seat-upload, /seat-plans, /seat-approve
│   │   ├── notices.py             # /notices, /notices-subscribe, /applications
│   │   └── student_records.py     # /verify-id, /import-grades, /import-schedule, /grades, /schedule, /delete-my-data
│   └── services/
│       ├── aiub_scraper.py        # Official AIUB noticeboard scraper
│       ├── crypto.py              # Fernet encryption & HMAC student ID hashing
│       ├── database.py            # Async SQLite persistence layer
│       ├── gemini_service.py      # Google Gemini text + image wrapper with privacy gate
│       ├── parsers.py             # In-memory PDF, Excel (.xlsx), CSV, JSON parsers
│       └── privacy.py             # Student ID validation & PII/credential blocker
├── data/
│   └── aiub_applications.json     # Editable directory of AIUB applications & links
├── tests/
│   └── test_bot_core.py           # Automated unit & integration tests
├── .env.example
├── .gitignore
├── requirements.txt
└── run.py
```

## Quick Start (Windows PowerShell)

1. **Create a virtual environment and install dependencies:**
   ```powershell
   cd D:\Projects\aiub-student-bot
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. **Create `.env` from `.env.example`:**
   ```powershell
   Copy-Item .env.example .env
   ```

3. **Generate a Fernet encryption key for student records:**
   ```powershell
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
   Paste the generated key into `ENCRYPTION_KEY=` in `.env`, along with your `DISCORD_TOKEN` and `GEMINI_API_KEY`.

4. **Invite the bot to your Discord server:**
   - Go to [Discord Developer Portal](https://discord.com/developers/applications) -> Create Application -> Bot -> Copy Token.
   - Under **OAuth2 -> URL Generator**, select scopes `bot` and `applications.commands`, and permissions `Send Messages`, `Embed Links`, `Attach Files`.
   - Open the generated invite URL to add the bot to your AIUB Discord server.

5. **Run the bot:**
   ```powershell
   python run.py
   ```

6. **Run tests:**
   ```powershell
   pytest -v
   ```

## Privacy & Security Guarantees

- **No Portal Credentials:** The bot never asks for or accepts AIUB Portal passwords or session cookies. Live portal sync should only be added if AIUB provides an official, approved integration.
- **No PII to Gemini:** Student IDs (`XX-XXXXX-X`), grades, personal schedules, and credentials are blocked before any Gemini API request.
- **Encrypted & Opt-In Storage:** Student grade/schedule imports are parsed in memory, never saved to disk as raw files, encrypted with Fernet only when `save_opt_in=True`, scoped strictly to the requesting Discord user, and erasable via `/delete-my-data`.

# AIUB Student Bot (`Zoro`) — Creator-Only Internal Operations Guide

> **Private Document (Creator Eyes Only):** Keep this repository **Private** on GitHub so internal operational notes, creator-only commands, and deployment details remain visible only to the bot creator (`Muhtasin-Ul-Azam`).

---

## 1. Creator-Only Slash Commands (Hidden from Regular Students)

These commands require `administrator` permission in Discord's `/` menu **and** verify the creator's Discord User ID at runtime:

| Command | Purpose | Notes |
| :--- | :--- | :--- |
| `/nickname [name]` | Set or reset Zoro's global wake-word nickname across all servers, voice channels, and DMs | Seeded automatically from `DEFAULT_BOT_NICKNAME=Zoro` on cloud restarts |
| `/aiub-sync` | Force-crawl core `aiub.edu` pages and refresh the local AIUB Knowledge Base immediately | Normal notice polling runs automatically every 10 minutes |

---

## 2. Server Admin & CR Tools (Hidden from Regular Students via `manage_guild`)

| Command | Purpose |
| :--- | :--- |
| `/setup-aiub-section` | Create dedicated `#aiub-notices` & `#aiub-student-chat` category/channels |
| `/notices-subscribe` | Subscribe an existing server channel to automatic `aiub.edu` notice broadcasts |
| `/chat-channel` | Set or clear an open chat channel where students don't need to `@mention` Zoro |
| `/setup-verification` | Configure the `Verified AIUB Student` role and verification portal channel |
| `/setup-courses` | Enable or disable any of the 16 AIUB departments' Guided Learning course sections (auto-locked behind `Verified AIUB Student`) |
| `/course-add` | Add any custom/elective AIUB course channel with a pinned Guided Learning Hub |
| `/seat-upload`, `/seat-plans`, `/seat-approve`, `/seat-delete` | Upload, review, approve, or delete official exam seat plans |

---

## 3. 24/7 Cloud Hosting & Keep-Alive Operations

- **Host:** Render Free Tier (\$0/month), **Frankfurt (EU Central)**, Docker (`Dockerfile` + `render.yaml`)
- **Live Base URL:** `https://aiub-student-bot-1sbv.onrender.com`
- **Health Endpoint:** `https://aiub-student-bot-1sbv.onrender.com/health`
- **OAuth2 Redirect URI:** `https://aiub-student-bot-1sbv.onrender.com/auth/callback`
- **24/7 Keep-Alive Cron:** `.github/workflows/keep-alive.yml` pings `/health` every 10 minutes via GitHub Actions so Render Free Tier stays awake 24/7.
- **Creator Private Review UI:** `https://aiub-student-bot-1sbv.onrender.com/review` (zero-knowledge RSA-2048 browser decryption; `Cache-Control: no-store`).

---

## 4. Performance Tuning & Benchmarking

Run the full subsystem benchmark anytime after code changes:
```powershell
python tools/benchmark_bot.py --base-url https://aiub-student-bot-1sbv.onrender.com
```
Latest measured numbers are saved in [`docs/BENCHMARK_RESULTS.md`](BENCHMARK_RESULTS.md).

Active performance optimizations:
- SQLite `WAL` + `synchronous=NORMAL` + `temp_store=MEMORY` + `16 MB` RAM cache
- Persistent pooled `aiohttp.ClientSession` (`TCPConnector(limit=10, ttl_dns_cache=300)`) for `aiub.edu`
- Gemini `thinking_level="MINIMAL"` for voice & casual chat, `LOW` for step-by-step tutoring
- Zero-probe FFmpeg voice playback (`-probesize 32768 -analyzeduration 0`)
- `Cache-Control` headers on `/verify`, `/manual`, and `/favicon.ico`

---

## 5. Mandatory Release Sync Checklist (Run After Every Feature Change)

Whenever features or commands change, keep all public surfaces in sync:
1. **Regenerate Student User Manual PDF:**
   ```powershell
   python tools/generate_user_manual.py https://aiub-student-bot-1sbv.onrender.com
   ```
2. **Run Unit Tests & Benchmark:**
   ```powershell
   pytest -v
   python tools/benchmark_bot.py --base-url https://aiub-student-bot-1sbv.onrender.com
   ```
3. **Commit & Push to GitHub (`master`):** Auto-deploys to Render Frankfurt & updates `/manual` live.
4. **Update Public Descriptions:**
   - Discord Developer Portal (`General Information` → **Description**)
   - Top.gg Listing (`https://top.gg/discord/bots/1580626308898230455/dashboard/edit`)

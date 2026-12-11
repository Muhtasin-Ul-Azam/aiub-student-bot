# 24/7 Cloud Hosting Guide for AIUB Student Bot (Zoro)

This project includes a production `Dockerfile` (with Python 3.12, FFmpeg, and libopus pre-installed) and `railway.json` so **both** the Discord bot (including Voice Chat) and the HTTPS Verification Portal run 24/7 even when your PC is turned off.

## Option A: Deploy to Railway (Recommended — ~3 Minutes)
1. Push `D:\Projects\aiub-student-bot` to a **private** GitHub repository (`.env`, `.venv/`, and `data/*.db` are already in `.gitignore` so secrets stay safe).
2. Create a new project on [Railway](https://railway.com) -> **Deploy from GitHub repo** -> select your repo.
3. Add a **Persistent Volume** mounted at `/app/data` (keeps your SQLite database, AIUB knowledge base, global nickname `Zoro`, and creator public key across deploys).
4. Under **Variables**, copy your key/values from your local `.env`:
   - `DISCORD_TOKEN`, `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`
   - `GEMINI_API_KEY`, `GEMINI_TEXT_MODEL`, `GEMINI_IMAGE_MODEL`
   - `ENCRYPTION_KEY`, `ID_HASH_SECRET`
   - `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM`
   - `VERIFY_PORTAL_ENABLED=true`, `VERIFY_PORTAL_HOST=0.0.0.0`
5. Under **Settings -> Networking**, click **Generate Domain** (e.g., `https://aiub-student-bot.up.railway.app`).
6. Set `VERIFY_PORTAL_BASE_URL=https://aiub-student-bot.up.railway.app` in Railway Variables, and add `https://aiub-student-bot.up.railway.app/auth/callback` under **Discord Developer Portal -> OAuth2 -> Redirects**.

## Option B: Any Linux VPS (Ubuntu / Debian)
```bash
git clone <your-private-repo-url>
cd aiub-student-bot
cp .env.example .env   # fill in your values
docker build -t aiub-student-bot .
docker run -d --name aiub-student-bot --restart unless-stopped \
  --env-file .env \
  -p 8088:8088 \
  -v $(pwd)/data:/app/data \
  aiub-student-bot
```
Put Nginx or Caddy in front of port `8088` for automatic HTTPS.

# Nightheast Telegram Downloader Bot

A feature-rich Telegram bot built with **Telethon (MTProto up to 2 GB uploads)** + **Bot API 9.4 (Coloured Inline Buttons & Mini App)** + **MongoDB (`pymongo` Async)** + **FFmpeg**, powered by the **Nightheast API** (`https://api.apipanel.in/nightheast`).

## Key Features
- **Nightheast API Integration (`GET /extract`)**: Supports `https://nightheast.com/video/<UUID>`, `/v/<UUID>`, or bare UUID with creator access code (`<link> <code>` or a live default access code in `/admin`).
- **Mandatory Ad-Gate Mode (`FREE_DAILY_LIMIT=0`)**: When daily free limit is set to `0` (via env or `/admin` → Daily & Size Limits), free users must watch a Monetag rewarded ad before **every** video watch and download. Premium users stay unlimited and ad-free.
- **MPEG-TS (`.ts`) → Streamable MP4**: Downloads Nightheast `.ts` streams cleanly as a single non-resumable stream (with HLS fallback) and remuxes to `+faststart` MP4 without re-encoding via `ffmpeg -c copy`.
- **Multi-API-Token Manager + Auto-Rotate** (`/admin`): Add multiple Nightheast Bearer API tokens, view monthly (`YYYY-MM`) request counts, keep **1 token ON** at a time, and auto-rotate on `401`/`402`/`429` token/quota errors (never on wrong access code `403`).
- **Coloured Inline Buttons & Bilingual UI (English / Hinglish)**: Edit-first UX, user profile, quota view, and instant language switching.
- **Upgraded Cinema Mini App Player & `/miniapp` Video Hub**: Latest-first saved video library, Paste Link + Access Code extractor tab, Watch/Download History tab, HLS player with speed/seek/PiP/fullscreen, and strict Monetag ad-gate support.
- **₹50 / 1 Month UPI QR Premium + Expiry Reminders**: Pure-Python `segno` UPI QR generator, payment screenshot approval buttons, and automatic 48h expiry reminders.
- **Instant Telegram `file_id` Caching, Archive Channel, Shareable Links & New User Alerts**: Repeat downloads send instantly from cache; every video supports `?start=vid_<id>` sharing and admin notifications.

## Project Structure
```text
├── main.py                  # Starts Telethon MTProto + Bot API client + aiohttp Mini App server
├── bot/
│   ├── config.py            # Environment config loader
│   ├── bot_api.py           # Bot API 9.4 HTTP client (coloured buttons, edit-first, sendPhoto)
│   ├── database.py          # MongoDB (pymongo AsyncMongoClient) persistence
│   ├── nightheast_api.py    # Nightheast API client, URL/code parser & token rotator
│   ├── downloader.py        # Async downloader (single-stream non-resumable, parallel range, aria2c, HLS)
│   ├── media.py             # FFmpeg / FFprobe metadata, +faststart MP4, JPEG thumbnails
│   ├── progress.py          # Rate-limited progress bar updater
│   ├── qr_payment.py        # Pure-Python segno UPI QR code generator
│   ├── webapp.py            # Built-in aiohttp health check & Mini App HLS player
│   ├── force_join.py        # Channel membership verifier
│   ├── fonts.py             # Unicode small-caps & safe caption renderer
│   ├── state.py             # Runtime shared state
│   ├── handlers_admin.py    # Admin panel, token manager, customization, approvals, broadcast
│   └── handlers_user.py     # User commands, QR payment flow, ad-gate, download/upload pipeline
├── tests/test_core.py       # Unit tests
├── Dockerfile               # Docker build with Python 3.12 + ffmpeg
├── render.yaml              # Render Blueprint config
├── Procfile                 # Process definition
├── .env.example             # Environment variable template
└── DEPLOY.md                # Step-by-step Render, Koyeb & MongoDB Atlas guide
```

## Environment Variables
| Variable | Required | Description |
| --- | --- | --- |
| `BOT_TOKEN` | Yes | Telegram bot token from `@BotFather` |
| `API_ID` | Yes | Telegram API ID from https://my.telegram.org |
| `API_HASH` | Yes | Telegram API Hash from https://my.telegram.org |
| `ADMIN_IDS` | Yes | Comma-separated numeric Telegram user IDs of admins |
| `MONGODB_URI` | Yes | MongoDB connection URI (MongoDB Atlas `mongodb+srv://...`) |
| `MONGODB_DB_NAME` | No | Database name (default: `nightheast_bot`) |
| `NIGHTHEAST_API_URL` | No | Nightheast API base or `/extract` URL (default: `https://api.apipanel.in/nightheast`) |
| `DEFAULT_NIGHTHEAST_API_TOKEN` | No | Optional initial Bearer API token imported on first startup |
| `NIGHTHEAST_ACCESS_CODE` | No | Optional default Nightheast creator access code (also editable in `/admin`) |
| `PUBLIC_BASE_URL` | For Mini App | Public HTTPS URL of your Render/Koyeb app (no trailing `/`) |
| `MONETAG_ZONE_ID` | No | Default Monetag TMA SDK Zone ID (default: `12472272`) |
| `FREE_DAILY_LIMIT` | No | Default daily free file limit (`0` = watch ad before every video watch & download; default: `5`) |
| `FREE_MAX_FILE_SIZE_MB` | No | Default free max file size in MB (default: `500`) |
| `PREMIUM_MAX_FILE_SIZE_MB` | No | Default premium max file size in MB (default: `2000`) |
| `PORT` | No | Web server port (default: `8000`) |
| `FORCE_JOIN_CHANNELS` | No | Initial comma-separated `@channel` or `-100...` IDs |

## Commands
### User Commands
- `/start` — Open main menu
- `/profile` (or `/myplan`, `/status`) — View profile, plan, daily quota, and switch language
- `/history` — View & replay personal watch/download history
- `/language` — Switch between English and Hinglish
- `/premium` — View ₹50 / 1 Month plan and buy via UPI QR
- `/cancel` — Cancel current prompt

### Admin Commands
- `/admin` — Open interactive Admin Panel (Stats, API Tokens, Live Customization, Access Code, Monetag Ads, Broadcast)
- `/addkey <token> [label]` — Add a Nightheast API Bearer token
- `/addpremium <user_id> <days>` — Grant Premium (`0` = Lifetime)
- `/delpremium <user_id>` — Revoke Premium
- `/ban <user_id>` / `/unban <user_id>` — Ban or unban a user
- `/user <user_id>` — View user info
- `/broadcast` — Reply to a message to broadcast to all non-banned users

## Local Setup
1. Install `ffmpeg` on your system and create a virtual environment:
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill in your credentials.
3. Run tests and start the bot:
   ```bash
   python3 -m unittest discover -s tests -v
   .venv/bin/python main.py
   ```

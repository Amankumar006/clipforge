# ClipForge Setup Guide

This guide covers everything needed to install, configure, run, and connect **ClipForge** locally from scratch, including **Groq** transcription/clip selection, **FFmpeg** captions and smart 9:16 framing, and **Google OAuth 2.0** for direct YouTube Shorts uploads and scheduling.

> **Security note:** Never commit `.env`, `.secrets/`, `client_secret*.json`, `youtube_tokens.json`, `jobs/`, or `cache/`. Keep all API keys and OAuth files local only.

---

## Architecture Overview

ClipForge runs as a local, single-user studio made of two repositories (the frontend repo lives inside `cliping/` and is ignored by the backend's `.gitignore`):

| Component | Path | Purpose |
| --- | --- | --- |
| Backend API | `app/main.py` | FastAPI server (jobs, file serving, saved-job library, YouTube OAuth & resumable uploads) |
| Pipeline | `app/pipeline.py` | Sequential pipeline: download → audio split → Groq Whisper → clip selection → FFmpeg render |
| Face Model | `app/assets/face_detection_yunet_2023mar.onnx` | Local YuNet ONNX model used for 2 FPS smart 9:16 face-tracking crops |
| Frontend UI | `cliping/` | Vite + React + TypeScript UI for generating, previewing, downloading, and scheduling Shorts |
| Local State | `cache/`, `jobs/`, `.secrets/` | Cached downloads/transcripts, rendered MP4 clips, and `0600` OAuth credentials/tokens (all gitignored) |

---

## 1. Prerequisites

| Requirement | Notes |
| --- | --- |
| **OS** | **macOS** is supported out of the box (`app/services/render.py` uses the `h264_videotoolbox` hardware encoder). See [Linux / Windows Note](#linux--windows-note) if running elsewhere. |
| **Python 3.10+** | Developed and tested on Python **3.12**. |
| **Node.js 18+** | Required for the Vite frontend **and** used by `yt-dlp` as a JavaScript runtime (`deno`, `node`, `bun`, or `quickjs` are auto-detected). |
| **FFmpeg with `libass` + `ffprobe`** | Required for burned-in ASS captions (`ass` filter) and media probing. |
| **Groq API Key** | Free-tier account works for transcription (`whisper-large-v3-turbo`) and clip ranking (`openai/gpt-oss-120b`). |
| **Google Cloud Project** | *Optional* — required only for connecting YouTube channels and uploading/scheduling directly from the UI. |

### Install FFmpeg (macOS)

Homebrew's standard `ffmpeg` build may omit `libass`. Install `ffmpeg-full` (or point `FFMPEG_PATH` to a `libass`-enabled binary that also includes `ffprobe` on `PATH`):

```bash
brew install ffmpeg-full
```

Verify `libass` (`ass` filter) and `ffprobe` are available:

```bash
ffmpeg -hide_banner -filters | grep ' ass '
ffprobe -version | head -n 1
```

If `ffmpeg` does not list `ass`, check `/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg` (Apple Silicon) or `/usr/local/opt/ffmpeg-full/bin/ffmpeg` (Intel), or set `FFMPEG_PATH` in `.env` (see Step 4). Note that `ffprobe` is invoked by name from `PATH`.

### Verify JavaScript Runtime for `yt-dlp`

YouTube extraction requires a JS runtime for `yt-dlp`. The backend automatically detects `deno`, `node`, `bun`, or `quickjs` on `PATH` (plus `/opt/homebrew/bin/node` and `/usr/local/bin/node` as fallbacks):

```bash
node --version
```

---

## 2. Clone & Install Dependencies

### Backend

```bash
git clone <your-backend-repo-url> clipforge-backend
cd clipforge-backend

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

Verify the bundled face-detection model exists (needed when `SMART_FRAMING=true`):

```bash
ls -lh app/assets/face_detection_yunet_2023mar.onnx
```

### Frontend

If the frontend is in a separate repo, clone it into `cliping/` inside the backend root (already ignored by `.gitignore`):

```bash
git clone <your-frontend-repo-url> cliping
npm --prefix cliping install
```

---

## 3. Get a Groq API Key

1. Sign in at <https://console.groq.com/>.
2. Create an API key under **API Keys**.
3. Save it locally in `.env` in Step 4 (never paste it into frontend code or commit it).

> **Rate limits:** The Groq client handles HTTP `429` responses automatically by waiting for `retry-after` and displaying status notes (for example, `waiting for rate limit (30s)`) in the UI. If a daily or hourly quota limit is hit, the job stops cleanly with a readable message; already-transcribed audio chunks stay cached under `cache/<video_id>/`.

---

## 4. Configure Environment Variables

Copy `.env.example` to `.env` in the backend root:

```bash
cp .env.example .env
```

Edit `.env` with your local values:

```env
# Maximum allowed video duration in minutes (default: 60)
MAX_MINUTES=60

# Required: Groq API key
GROQ_API_KEY=<your-groq-api-key>

# Optional Groq model and token-per-minute overrides
GROQ_MODEL=openai/gpt-oss-120b
GROQ_WHISPER_MODEL=whisper-large-v3-turbo
GROQ_TPM_LIMIT=8000

# Burned-in ASS captions (default: true; requires FFmpeg with libass)
CAPTIONS_ENABLED=true

# Smart 9:16 face-tracking crop with blurred full-frame fallback (default: true)
SMART_FRAMING=true

# Optional FFmpeg override (must include the libass 'ass' filter)
# FFMPEG_PATH=/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg
# CAPTION_FONT=Helvetica Neue

# Optional backend/frontend URL overrides
# BASE_URL=http://localhost:8000
# FRONTEND_URL=http://localhost:5173

# Optional YouTube OAuth settings (recommended: use .secrets/google_client_secret.json instead)
# YOUTUBE_CLIENT_ID=<your-google-oauth-client-id>
# YOUTUBE_CLIENT_SECRET=<your-google-oauth-client-secret>
# YOUTUBE_CLIENT_SECRETS_FILE=.secrets/google_client_secret.json
# YOUTUBE_REDIRECT_URI=http://localhost:8000/youtube/callback
```

### Variable Reference

| Variable | Default | Description |
| --- | --- | --- |
| `GROQ_API_KEY` | *(required)* | API key for Whisper transcription and LLM clip ranking |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Chat model used for candidate extraction and ranking |
| `GROQ_WHISPER_MODEL` | `whisper-large-v3-turbo` | Whisper model used for chunk transcription with word timestamps |
| `GROQ_TPM_LIMIT` | `8000` | Prompt-token budgeting limit for chunking and ranking calls |
| `MAX_MINUTES` | `60` | Maximum allowed source video duration (1s container tolerance applied) |
| `CAPTIONS_ENABLED` | `true` | Default burned-in caption setting (can also be toggled in the UI or per job) |
| `SMART_FRAMING` | `true` | Enables local YuNet face tracking + scene cuts + blurred fallback |
| `FFMPEG_PATH` | *(auto-detected)* | Explicit path to a `libass`-enabled FFmpeg binary |
| `CAPTION_FONT` | `Helvetica Neue` | Font name written into generated ASS subtitle files |
| `BASE_URL` | `http://localhost:8000` | Base URL used in returned clip `file_url` links and default redirect URI |
| `FRONTEND_URL` | `http://localhost:5173` | Where `/youtube/callback` redirects after OAuth completes |
| `CHANNEL_PROFILES_PATH` | `.secrets/channel_profiles.json` | Optional local (gitignored) per-channel Shorts packaging profiles |
| `YOUTUBE_CLIENT_ID` | *(empty)* | Optional env-var alternative to the downloaded OAuth client JSON |
| `YOUTUBE_CLIENT_SECRET` | *(empty)* | Optional env-var alternative to the downloaded OAuth client JSON |
| `YOUTUBE_CLIENT_SECRETS_FILE` | `.secrets/google_client_secret.json` | Default path for the primary Google OAuth client JSON |
| `YOUTUBE_REDIRECT_URI` | `${BASE_URL}/youtube/callback` | Must match the Authorized Redirect URI in Google Cloud Console |

### Optional Frontend Environment Variable

`cliping/` calls `http://localhost:8000` by default. To point it at another backend URL, create `cliping/.env.local`:

```env
VITE_API_BASE=http://localhost:8000
```

CORS in `app/config.py` allows `http://localhost:5173` and `http://127.0.0.1:5173` by default. If you serve the frontend from a different origin, update `cors_origins` in `app/config.py`.

---

## 5. Google Cloud & YouTube OAuth 2.0 Setup

Skip this section if you only want to generate, preview, and download clips. Complete it to connect one or more YouTube channels and upload/schedule Shorts directly from ClipForge.

### Step 5.1 — Create a Google Cloud Project

1. Open <https://console.cloud.google.com/>.
2. Click the project selector at the top → **New Project**.
3. Enter a project name (e.g., `clipforge-local`) and click **Create**.
4. Make sure the new project is selected in the top bar.

### Step 5.2 — Enable YouTube Data API v3

1. Go to **APIs & Services → Library**.
2. Search for **YouTube Data API v3**.
3. Open it and click **Enable**.

### Step 5.3 — Configure the OAuth Consent Screen & Scopes

1. Open **Google Auth Platform → Overview** (or **APIs & Services → OAuth consent screen** in the classic layout) and click **Get started**.
2. **App information:**
   - **App name:** e.g., `ClipForge Local`
   - **User support email:** `<your-email>@gmail.com`
3. **Audience / User type:**
   - Select **External** for personal `@gmail.com` accounts (use **Internal** only if you are inside a Google Workspace organization and only connecting org accounts).
4. **Contact information:**
   - **Developer contact email:** `<your-email>@gmail.com`
5. Agree to the policy and click **Create / Finish**.
6. Under **Google Auth Platform → Data Access** (or **Scopes**), click **Add or Remove Scopes** and add exactly the two scopes ClipForge requests:
   - `https://www.googleapis.com/auth/youtube.upload` (upload & schedule videos)
   - `https://www.googleapis.com/auth/youtube.readonly` (read connected channel name, handle, and avatar)
7. Save the scopes.

### Step 5.4 — Add Test Users (Fixes `Error 403: access_denied`)

While your app's publishing status is **Testing** (the default for new apps), Google blocks every account that is not explicitly listed as a test user with:

> `Access blocked: <App Name> has not completed the Google verification process` — `Error 403: access_denied`

To fix this properly:

1. Go to **Google Auth Platform → Audience** (`https://console.cloud.google.com/auth/audience?project=<your-project-id>`).
   *(Classic menu: **APIs & Services → OAuth consent screen**.)*
2. Confirm **Publishing status** is **Testing**.
3. Scroll to **Test users** and click **+ Add users**.
4. Enter the Google account email address for **every** account that owns or manages a YouTube channel you plan to connect (e.g., `<your-channel-owner>@gmail.com`).
5. Click **Save** and confirm each email appears in the **Test users** list.

#### Publishing Status Trade-offs

| Mode | User Limit | Refresh Token Lifetime | Notes |
| --- | --- | --- | --- |
| **Testing** *(recommended for local use)* | Up to 100 listed test users | **Expires every 7 days** | No public verification required. Re-click **Connect** once a week when tokens expire. |
| **In production (unverified)** | Up to 100 users | Does not expire after 7 days | Shows an *"unverified app"* warning screen during sign-in; avoid unless you understand the risks. |
| **In production (verified)** | Public scale | Does not expire after 7 days | Required for >100 users. Because `youtube.upload` is a sensitive/restricted scope, Google requires app verification, a demo video, privacy policy, and potentially a security assessment (e.g., CASA). |

### Step 5.5 — Create a Web Application OAuth Client & Redirect URI

1. Go to **Google Auth Platform → Clients** (or **APIs & Services → Credentials → + Create Credentials → OAuth client ID**).
2. **Application type:** **Web application**.
3. **Name:** e.g., `ClipForge Web`.
4. Under **Authorized redirect URIs**, click **+ Add URI** and enter this exact URL (no trailing slash):

   ```text
   http://localhost:8000/youtube/callback
   ```

   *(If you changed `BASE_URL` or `YOUTUBE_REDIRECT_URI` in `.env`, add that exact callback URL instead.)*
5. Click **Create**.
6. Click **Download JSON** to download `client_secret_<id>.apps.googleusercontent.com.json`.

### Step 5.6 — Store the Downloaded JSON Safely

Move the downloaded file out of `~/Downloads` into `.secrets/` with owner-only permissions so no unprotected copy remains in your Downloads folder:

```bash
mkdir -p -m 700 .secrets
mv ~/Downloads/client_secret_*.json .secrets/google_client_secret.json
chmod 600 .secrets/google_client_secret.json
```

*(If you prefer `.env` instead of a JSON file, leave `.secrets/google_client_secret.json` absent and set `YOUTUBE_CLIENT_ID` and `YOUTUBE_CLIENT_SECRET` in `.env`.)*

Verify Git ignores all local secret paths before committing anything:

```bash
git check-ignore -v .env .secrets/google_client_secret.json .secrets/youtube_tokens.json
```

Expected: each path should match `.gitignore` (`.env`, `.secrets/`).

### Step 5.7 — Connecting Multiple YouTube Channels (Optional)

You have two options:

1. **One Google Cloud project for multiple channels:**
   - Add each channel owner's Google email under **Audience → Test users** (Step 5.4).
   - Click **Connect YouTube** / **Add channel** in ClipForge; Google's account and channel picker opens (`prompt=consent select_account`), letting you choose a different Google account or Brand Account each time.
2. **Separate Google Cloud project per channel** (isolates each channel's API upload bucket of 100 uploads/day):
   - Repeat Steps 5.1–5.5 for the second project (same redirect URI: `http://localhost:8000/youtube/callback`).
   - Save the second JSON file as `.secrets/<channel_key>_client_secret.json` (for example, `.secrets/channel_two_client_secret.json`) with `chmod 600`.
   - Optionally add friendly button labels in `.secrets/oauth_labels.json` (`chmod 600`):

     ```json
     {
       "default": "Primary Channel",
       "channel_two": "Second Channel"
     }
     ```

   - ClipForge automatically discovers `.secrets/google_client_secret.json` (key `default`) plus every `.secrets/*_client_secret.json` file, shows a separate **Connect `<Label>`** button for each unconnected client, and records each channel's `client_key` in `.secrets/youtube_tokens.json` so token refreshes and uploads always use the matching Google Cloud project.

---

## 6. Run the App

Open two terminals from the repository root.

### Terminal 1 — Backend (FastAPI / Uvicorn)

```bash
source .venv/bin/activate
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### Terminal 2 — Frontend (Vite)

```bash
npm --prefix cliping run dev -- --host 127.0.0.1 --port 5173
```

Open **`http://localhost:5173/`** in your browser.

### Quick Health Checks

```bash
curl -sS http://localhost:8000/youtube/status
curl -sS http://localhost:8000/library/jobs
```

With YouTube OAuth JSON installed, `/youtube/status` returns `"configured": true` and lists your configured `clients` (only `key`, `label`, and `redirect_uri` — never client IDs, client secrets, or tokens).

---

## 7. Connect Your YouTube Channel & Schedule Shorts

1. Open **`http://localhost:5173/`**.
2. In the top-right header, click **Connect YouTube** (or **Connect `<Label>`** if multiple OAuth clients are configured).
   - If OAuth credentials are not found, clicking **Connect YouTube** opens the setup panel with your exact redirect URI and `.secrets/google_client_secret.json` path, plus a **Re-check** button.
3. Choose the Google account and specific YouTube channel (or Brand Account) you want to connect.
4. If Google displays **"Google hasn't verified this app"**, click **Continue** (expected for your own local Testing-mode app).
5. Review and approve the requested permissions (`youtube.upload` and `youtube.readonly`).
6. Google redirects back to `http://localhost:8000/youtube/callback`, which exchanges the authorization code using **PKCE (`S256`)**, verifies the CSRF `state` token, fetches channel details, writes tokens atomically to `.secrets/youtube_tokens.json` (`0600` permissions), and redirects back to `http://localhost:5173/?youtube=connected&channel=<title>`.
7. Your connected channel pill (avatar, name, handle) appears in the header. Click `×` on a pill to revoke and disconnect it locally.
8. On any clip card (from the current job or **Saved jobs**), click **YouTube** to open **Push to YouTube Shorts**:
   - *(Optional)* In **Draft title, caption & tags**, choose a channel profile, add optional **Source title**, **Creator credit**, or **Missing context** (especially helpful for visual or non-English clips), and click **Generate draft**.
   - Review the **top 3 distinct title choices** (with a **`~40`-char mobile preview** and alignment/grounding warnings), optionally expand **View all 6 ranked candidates**, edit **Title**, **Description & hashtags**, and **Tags**, and copy the suggested **Pinned comment**.
   - Select the target channel, category, languages, **Made for kids**, **Notify subscribers**, and choose **Schedule** (automatically sets `privacyStatus: "private"` and `publishAt` in UTC, required by the YouTube Data API), **Public now**, **Unlisted**, or **Private**.
   - Watch live streaming upload progress (`4 MiB` resumable chunks) directly on the clip card, then click **View** to open the resulting YouTube Short URL.

> **Important:** Generating a draft **never** uploads or schedules automatically. Review and edit every field before clicking **Upload & Schedule** / **Upload to YouTube**.

---

## 7.1. Shorts Packaging Profiles & Caching (Optional)

ClipForge ships with a generic `profiles.example.json` (no personal channels or emails) and reads optional private profiles from `.secrets/channel_profiles.json` (gitignored).

```bash
mkdir -p -m 700 .secrets
cp profiles.example.json .secrets/channel_profiles.json
chmod 600 .secrets/channel_profiles.json
```

Each profile entry lets you customize:
- `channel_id`: auto-selects this profile when that YouTube channel is selected in the modal.
- `niche`, `tone`, `footer_template` (supports `{credit}` — omitted cleanly if empty), `default_hashtags`, `banned_phrases`.
- `default_category_id`, `default_language`, `default_audio_language`.
- `example_titles` and `outlier_examples` (`[{ "title": "...", "multiplier": 4.2, "note": "..." }]`): refine these manually later from your own top-performing Shorts (e.g. `views ÷ median views of recent comparable Shorts`). These are passed as **style inspiration only** — the generator is instructed never to copy names or claims from examples.

### On-Video Captions vs. Post Captions

- ClipForge keeps its existing burned-in ASS subtitles (`app/services/captions.py`, `3–5` words per line) unchanged for spoken clips.
- If a source video already has burned-in subtitles, uncheck **Burn in captions** when generating the job to avoid double subtitles.

### Caching & Limitations

- Metadata drafts use at most **2 compact Groq calls** per uncached clip (6 candidate generation + position-shuffled ranking with heuristic fallback) and cache results in `jobs/<job_id>/metadata.json` keyed by transcript, profile, context, model, and prompt version. Reopening the modal and clicking **Generate draft** with identical inputs returns the cached draft with zero API calls; the refresh button forces regeneration.
- **Experiment, not a guarantee:** Strong packaging helps search classification and early viewer comprehension, but Shorts reach depends heavily on the actual video hook (`0–3s`), retention, and audience fit.
- **Visual / non-English clips:** Without an `.ass` transcript or `candidates.json` excerpt, add a brief description in **Missing context** describing the opening seconds so titles remain grounded.
- **Grounding warnings are heuristic:** Automated checks flag capitalized words or numbers missing from the transcript/context; always double-check names, episodes, and claims manually before publishing.
- **Groq free-tier limits:** `POST /clips/metadata` reuses `GroqClient` (`429` retry handling and daily-limit error reporting).

---

## 8. Useful Features & Developer Commands

### API Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/jobs` | Queue a clip job (`url`, optional `captions`, `prompt_names`, `caption_corrections`) |
| `GET` | `/jobs/{job_id}` | Poll job status, active stage, rate-limit notes, and generated clips |
| `GET` | `/files/{job_id}/{name}` | Stream/download a generated MP4 file |
| `GET` | `/library/jobs` | List recent saved job folders in `jobs/` containing MP4 clips |
| `GET` | `/metadata/profiles` | List safe channel profile metadata (no secrets) |
| `POST` | `/clips/metadata` | Generate or return cached Shorts titles, description, hashtags, tags, and pinned comment |
| `GET` | `/youtube/status` | Check OAuth configuration, client labels, and connected channels (no secrets) |
| `POST` | `/youtube/connect` | Start Google OAuth2 + PKCE flow (optional `{ "client_key": "..." }`) |
| `GET` | `/youtube/callback` | Handle Google OAuth redirect and save tokens locally |
| `DELETE` | `/youtube/channels/{channel_id}` | Revoke and remove a connected channel locally |
| `POST` | `/youtube/upload` | Queue a background resumable upload/schedule from `jobs/<job_id>/<filename>` |
| `GET` | `/youtube/uploads` | List tracked upload tasks and progress |
| `GET` | `/youtube/uploads/{upload_id}` | Poll a single upload task |

### Per-Video Whisper Prompt & Caption Corrections

When submitting directly via `POST /jobs`, you can pass optional glossary fields (saved to `cache/<video_id>/glossary.json` for reuse):

```json
{
  "url": "https://www.youtube.com/watch?v=<video_id>",
  "captions": true,
  "prompt_names": ["Name One", "Brand Name"],
  "caption_corrections": {
    "misheard phrase": "exact phrase"
  }
}
```

### Frontend Build & Typecheck

```bash
npm --prefix cliping run typecheck
npm --prefix cliping run build
npm --prefix cliping run lint
```

### Caching & Disk Management

- Downloads and per-chunk Whisper transcripts are cached under `cache/<video_id>/` (keyed by transcription settings hash); temporary audio chunks and temp files are removed automatically after each job.
- Finished clips live in `jobs/<job_id>/` alongside `candidates.json` (useful for debugging clip selection and ranking). Delete old folders under `cache/` and `jobs/` whenever you want to reclaim disk space.

---

## 9. Linux / Windows Note

Out of the box, `app/services/render.py` encodes with `-c:v h264_videotoolbox -b:v 6M` (macOS hardware acceleration). To run on Linux or Windows:

1. Install FFmpeg with `libass` (most distro packages include it) and a local font such as `fonts-dejavu-core` or `fonts-noto-core`.
2. Set `CAPTION_FONT=DejaVu Sans` (or another installed font) in `.env`.
3. Replace `"-c:v", "h264_videotoolbox", "-b:v", "6M"` in `app/services/render.py` with a CPU encoder such as `"-c:v", "libx264", "-preset", "veryfast", "-crf", "21"`.

---

## 10. Troubleshooting

| Symptom | Cause & Fix |
| --- | --- |
| `Error 403: access_denied` ("has not completed the Google verification process") | App is in **Testing** mode and your email is missing from **Test users**. Add every channel owner's email under **Google Auth Platform → Audience → Test users** and click **Save** (Step 5.4). |
| `redirect_uri_mismatch` | The Authorized Redirect URI in Google Cloud Console does not exactly match `YOUTUBE_REDIRECT_URI` (default `http://localhost:8000/youtube/callback`, no trailing slash). |
| `invalid_grant` / sign-in stops working after ~7 days | Expected for **Testing**-mode OAuth apps — Google expires refresh tokens after 7 days. Re-click **Connect** (or switch to Production mode if you understand the trade-offs in Step 5.4). |
| `YouTube daily upload limit reached` (`uploadLimitExceeded`) | Channel-level anti-spam cap enforced by YouTube (stricter on new/small channels). Wait 24 hours before uploading again. |
| `YouTube API daily quota exceeded` (`quotaExceeded`) | Google Cloud project hit its daily YouTube API limit (separate projects get separate buckets; see Step 5.7). |
| `Burned-in captions require FFmpeg with libass support` | Install `ffmpeg-full` (`brew install ffmpeg-full`), set `FFMPEG_PATH` in `.env`, or disable captions for the job. |
| `yt-dlp` warning about missing JS runtime or HTTP `403` | Ensure `node` (or `deno`/`bun`/`quickjs`) is installed and on `PATH`, and upgrade `yt-dlp`: `source .venv/bin/activate && pip install -U yt-dlp`. |
| `GROQ_API_KEY is not set` | Create `.env` from `.env.example`, set `GROQ_API_KEY`, and restart Uvicorn. |
| `Face detection model not found` | Confirm `app/assets/face_detection_yunet_2023mar.onnx` exists, or set `SMART_FRAMING=false`. |
| `h264_videotoolbox` encoder error | Running on non-macOS hardware; switch to `libx264` (see Section 9). |
| Clips/channels don't load in the browser | Confirm backend is running on port `8000`, frontend is on `http://localhost:5173` (or `http://127.0.0.1:5173`), and `VITE_API_BASE` matches. |

---

## 11. Open-Source Pre-Push Checklist

Before publishing a fork or pushing changes:

- Run `git status` and confirm `.env`, `.secrets/`, `client_secret*.json`, `youtube_tokens.json`, `jobs/`, and `cache/` are **not** listed or staged.
- Review any personal notes/docs (such as local channel-memory markdown files) and exclude them from public commits.
- Confirm `.env.example` contains placeholders only.

# ClipForge Setup Guide

This guide covers everything needed to install, configure, run, and connect **ClipForge** locally from scratch, including **local Whisper** or **Groq** transcription and clip selection, **FFmpeg** captions and smart 9:16 framing, and **Google OAuth 2.0** for direct YouTube Shorts uploads and scheduling.

> **Security note:** Never commit `.env`, `.secrets/`, `client_secret*.json`, `youtube_tokens.json`, `jobs/`, or `cache/`. Keep all API keys and OAuth files local only.

---

## Architecture Overview

ClipForge runs as a local, single-user studio inside one repository:

| Component | Path | Purpose |
| --- | --- | --- |
| Backend API | `app/main.py`, `app/application.py`, `app/routes/` | FastAPI server (jobs, file serving, saved-job library, YouTube OAuth & resumable uploads) |
| Pipeline | `app/pipeline.py` | Sequential pipeline: file import or download → audio split → local or Groq Whisper → clip selection → FFmpeg render |
| Face Model | `app/assets/face_detection_yunet_2023mar.onnx` | Local YuNet ONNX model used for Smart and Active speaker crops |
| Frontend UI | `frontend/` | Vite + React + TypeScript UI for generating, previewing, downloading, and scheduling Shorts |
| Local State | `cache/`, `jobs/`, `.secrets/` | Cached downloads/transcripts, rendered MP4 clips, and `0600` OAuth credentials/tokens (all gitignored) |

---

## 1. Prerequisites

| Requirement | Notes |
| --- | --- |
| **OS** | **macOS** supports auto-selection of VideoToolbox or libx264. See [Linux / Windows Note](#linux--windows-note) if running elsewhere. |
| **Python 3.10+** | Developed and tested on Python **3.12**. |
| **Node.js 20.19+ (20.x) or 22.12+** | Required for the Vite frontend **and** used by `yt-dlp` as a JavaScript runtime (`deno`, `node`, `bun`, or `quickjs` are auto-detected). |
| **FFmpeg with `libass` + `ffprobe`** | Required for burned-in ASS captions (`ass` filter) and media probing. |
| **Groq API Key (optional)** | Check your account limits for transcription (`whisper-large-v3-turbo`) and clip ranking (`openai/gpt-oss-120b`). |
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

### Quick start for macOS and Linux

After installing the prerequisites, run the following commands.

```bash
git clone https://github.com/Amankumar006/clipforge.git
cd clipforge
python3 start.py
```

Open <http://127.0.0.1:5173>. Ctrl+C stops both servers. The first run installs dependencies into `.venv` and `frontend/node_modules`. The launcher runs the installers again when their input files change. Use `--refresh` to force reinstallation or `--install-only` to skip starting the servers. The launcher preserves existing configuration. After editing `.env`, restart with the same command.

For a key-free test, follow the [offline demo](docs/demo.md). For Groq processing, continue with sections 3 and 4. Skip the manual startup steps in section 6 if the launcher is already running.

### Manual backend installation

```bash
git clone https://github.com/Amankumar006/clipforge.git
cd clipforge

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

```bash
npm --prefix frontend ci
```

---

### Local Whisper

From the project root run `python3 start.py --local`. This installs [faster-whisper](https://github.com/SYSTRAN/faster-whisper) with its native dependencies into the project environment and checks the selected multilingual model. Internet access is needed for missing packages or weights during setup. Add `--install-only` to prepare without launching. Ordinary jobs use only cached weights. If the model cannot load the job stops, with no automatic switch to a cloud service.

The default `LOCAL_WHISPER_MODEL=base` uses CPU int8 inference. Other supported values are `tiny`, `small` and `medium`. Change the setting in `.env` and repeat setup to switch. Keep enough space for the model, a copy of imported media in `jobs/<id>/source/input.mp4` and the rendered clips. MP4 and MOV imports need an initial file-type box, an audio track and a video track. The default maximum duration is 60 minutes.

The [local selector](app/services/highlights.py) groups timed words at punctuation and pauses. It evaluates passages lasting 5–60 seconds, avoids long gaps and discards repeated phrases. Opening cues, detail, speech pacing and sentence completion contribute up to 25 points each. Word-based cues currently favor English and Hindi. The top five distinct, non-overlapping cuts are eligible for export. A video may yield fewer clips or none. Check the timing, transcript and meaning before publishing.

Local and cloud transcripts and per-video glossaries use separate caches. Local mode still downloads the source for URL jobs. To keep content offline, import a local file, enter publishing metadata manually and skip YouTube actions.

## 3. Get a Groq API Key

1. Sign in at <https://console.groq.com/>.
2. Create an API key under **API Keys**.
3. Save it locally in `.env` in Step 4 (never paste it into frontend code or commit it).

> **Rate limits:** The Groq client handles HTTP `429` responses automatically by waiting for `retry-after` and displaying status notes (for example, `waiting for rate limit (30s)`) in the UI. If a daily or hourly quota limit is hit, the job stops cleanly with a readable message; already-transcribed audio chunks stay cached under `cache/<video_id>/`.

---

## 4. Configure Environment Variables

Copy `.env.example` to `.env` in the backend root:

```bash
cp -n .env.example .env
```

Edit `.env` with your local values:

```env
# Maximum allowed video duration in minutes (default: 60)
MAX_MINUTES=60

# Only for Groq transcription, ranking and optional drafts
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
| `GROQ_API_KEY` | *(optional)* | Groq transcription, LLM ranking and publishing drafts |
| `LOCAL_WHISPER_MODEL` | `base` | CPU Whisper model installed by `python3 start.py --local` |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Chat model used for candidate extraction and ranking |
| `GROQ_WHISPER_MODEL` | `whisper-large-v3-turbo` | Whisper model used for chunk transcription with word timestamps |
| `GROQ_TPM_LIMIT` | `8000` | Prompt-token budgeting limit for chunking and ranking calls |
| `MAX_MINUTES` | `60` | Maximum allowed source video duration (1s container tolerance applied) |
| `CAPTIONS_ENABLED` | `true` | Default burned-in caption setting (can also be toggled in the UI or per job) |
| `SMART_FRAMING` | `true` | Enables local YuNet face tracking + scene cuts + blurred fallback |
| `VIDEO_ENCODER` | `auto` | Test VideoToolbox, then libx264. Set `libx264` to force software encoding for clips and branded copies. |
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

`frontend/` calls `http://localhost:8000` by default. To point it at another backend URL, create `frontend/.env.local`:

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

#### OAuth testing

Keep local development in testing mode. Reconnect if a testing token expires. Before distributing a hosted integration, review [Google's OAuth policies](https://developers.google.com/identity/protocols/oauth2/policies) and [YouTube API policies](https://developers.google.com/youtube/terms/developer-policies). Each installation should use its own credentials.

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

Replace the example filename below with the exact downloaded name. Move that one file out of `~/Downloads` into `.secrets/` with owner-only permissions so no unprotected copy remains in your Downloads folder:

```bash
mkdir -p -m 700 .secrets
mv -i ~/Downloads/client_secret_REPLACE_WITH_YOUR_FILENAME.json .secrets/google_client_secret.json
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
2. **Multiple OAuth clients** for separately administered projects. Use the matching client for each account. Respect the applicable API quotas.
   - Repeat Steps 5.1–5.5 for the second project (same redirect URI: `http://localhost:8000/youtube/callback`).
   - Save the second JSON file as `.secrets/<channel_key>_client_secret.json` (for example, `.secrets/channel_two_client_secret.json`) with `chmod 600`.
   - Optionally add friendly button labels in `.secrets/oauth_labels.json` (`chmod 600`):

     ```json
     {
       "default": "Primary Channel",
       "channel_two": "Second Channel"
     }
     ```

   - ClipForge automatically discovers `.secrets/google_client_secret.json` (key `default`) plus every `.secrets/*_client_secret.json` file, shows a separate connection button for each client, and records each channel's `client_key` in `.secrets/youtube_tokens.json` so token refreshes and uploads always use the matching Google Cloud project.

---

## 6. Run the App

Open two terminals from the repository root.

### Terminal 1 — Backend (FastAPI / Uvicorn)

```bash
source .venv/bin/activate
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Access logging is disabled here to keep OAuth callback parameters out of terminal output.

### Terminal 2 — Frontend (Vite)

```bash
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173 --strictPort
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
4. Check the app identity and requested permissions. Stop if the consent screen is unexpected or you do not recognize the OAuth client.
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
cp -n profiles.example.json .secrets/channel_profiles.json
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
| `POST` | `/studio/media/{kind}` | Import raw video or music bytes as `application/octet-stream` and receive a local media ID, kind and duration |
| `GET` | `/studio/media/{kind}/{key}` | Preview a prepared Studio track by media ID |
| `GET` | `/studio/{job}/{filename}` | Read clip revision, duration, caption cues and style |
| `POST` | `/studio/{job}/{filename}/pauses` | Scan audio and return the clip revision and proposed `cuts` in source seconds |
| `POST` | `/studio/{job}/{filename}/export` | Render a copy using the revision, trim range, cues and optional cuts, style, clean track, layers and mix |
| `GET` | `/jobs/defaults/config` | Server caption and framing defaults |
| `GET` | `/jobs` | Recent clip jobs, including active and interrupted jobs |
| `GET` | `/processing` | Check local model and Groq key availability without exposing credentials |
| `POST` | `/jobs/file` | Local only. Raw MP4/MOV bytes as `application/octet-stream`. Optional `X-ClipForge-Options` contains percent-encoded JSON with framing, captions and glossary options. |
| `POST` | `/jobs` | Queue a clip job (`url`, `processing` set to `local` or `groq` (default), optional `framing`, `captions`, `prompt_names`, `caption_corrections`) |
| `GET` | `/jobs/{job_id}` | Poll job status, active stage, rate-limit notes, and generated clips |
| `GET` | `/files/{job_id}/{name}` | Stream/download a generated MP4 file |
| `GET` | `/library/jobs` | Completed exports, newest jobs first. Use `offset` and `limit` (default 20, maximum 100) |
| `GET` | `/metadata/profiles` | List safe channel profile metadata (no secrets) |
| `POST` | `/clips/metadata` | Generate or return cached Shorts titles, description, hashtags, tags, and pinned comment |
| `GET` | `/youtube/status` | Check OAuth configuration, client labels, and connected channels (no secrets) |
| `POST` | `/youtube/connect` | Start Google OAuth2 + PKCE flow (optional `{ "client_key": "..." }`) |
| `GET` | `/youtube/callback` | Handle Google OAuth redirect and save tokens locally |
| `DELETE` | `/youtube/channels/{channel_id}` | Revoke and remove a connected channel locally |
| `POST` | `/youtube/upload` | Queue a background resumable upload/schedule from `jobs/<job_id>/<filename>` |
| `GET` | `/youtube/uploads` | List tracked upload tasks and progress |
| `GET` | `/youtube/uploads/{upload_id}` | Poll a single upload task |
| `PATCH` | `/youtube/uploads/{upload_id}` | Edit queued or failed upload settings |
| `POST` | `/youtube/uploads/{upload_id}/retry` | Retry a confirmed failure with an optional new time |
| `GET` | `/youtube/channels/{channel_id}/scheduled` | Check the schedule and suggested slot |
| `GET` | `/branding/profiles` | List branding presets |
| `POST` | `/branding/profiles` | Save a preset and its chosen logo reference |
| `POST` | `/branding/logos` | Store a new logo with a unique key |
| `GET` | `/branding/logos/{logo_key}` | Read a logo PNG |
| `POST` | `/branding/preview` | Preview a frame using export filters |
| `POST` | `/branding/apply` | Queue a new branded copy |
| `GET` | `/branding/jobs` | List recent renders |
| `GET` | `/branding/jobs/{render_id}` | Read render progress |

### Framing and recovery

Select **Smart** for face tracking or **Center crop** for a fixed crop. Select **Full picture** to retain the entire image over a blurred background. Disable generated captions if subtitles are already visible. The API accepts `smart`, `speaker`, `center` and `full`. For new clips, Cinema Frame uses the original download and final cut, then reapplies generated captions. This replaces earlier graphic overlays. For legacy files without source references it uses the selected video, so a previous crop cannot be recovered.

Selection targets 20–60 seconds. Sentence alignment may produce clips of 5–90 seconds. The final trim moves at most two seconds, stays inside that range and respects the source end.

Use one backend process. Clip and branding histories retain active jobs and the last 100 terminal records per queue. Restart marks interrupted work as failed. Check **Recent activity** after reloading. Reconnect after a polling outage to refresh progress without starting a new job.

If the server cannot confirm the final upload, check the channel in YouTube Studio before starting another upload. Retrying that entry is disabled to prevent duplicates. Failed local reservations count toward spacing limits. Schedule guidance flags partial remote history when the channel has more than 25 uploads.

### Studio media tracks

Use **Tracks** to layer muted video and background audio over the current clip. The default mix keeps the original at 100%, starts music at 20% and fades each music item in and out over 0.5 seconds. The player's mute button affects preview only. Adjust the mix to mute audio in the exported copy.

ClipForge inserts media at the playhead or the next available gap. Initial B-roll lasts up to three seconds. Music fills the available space up to its file duration. Drag to move items or enter exact times in seconds. A full-frame insert fills the portrait crop. Each square inset covers 40% of the frame width. Captions render above the video layers. Review quiet speech and music balance in the rendered copy.

The browser imports only through a loopback API. Keep the servers on localhost. Each upload can be up to 256 MiB. The server saves up to 120 seconds of normalized media under `cache/.studio/media/`. Video uses H.264 and audio uses AAC. Removing a timeline item leaves the cached copy available for undo. To reclaim space, close the editor and remove unused cached media. Existing MP4 exports are independent of that cache.

The export endpoint accepts up to eight `layers`. Each item specifies its media `id`, `kind` (`video` or `music`), source timeline `start` and `end`, optional file `offset` and video `layout` (`cover`, `left` or `right`). Each item needs at least 0.2 seconds and must fit its file. Avoid overlaps within one track. The `mix` object accepts `source` and `music` from 0 to 100, and `fade` from 0 to 5 seconds. For example, add these fields to a Studio edit after replacing the ID with one returned by the music import.

```json
{
  "layers": [{"id": "<media-id>", "kind": "music", "start": 0, "end": 3, "offset": 0}],
  "mix": {"source": 100, "music": 18, "fade": 0.6}
}
```

Trimming the beginning of a layer advances its file offset. During playback the media clock skips removed pauses, so music stays continuous. The saved MP4 contains the finished mix and overlay. To change track placement, stay on the original edit before navigating away. Browser presets store caption styling, volume and fade settings only. Clearing site data removes them.

### Speaker tracking, pauses and caption animation

Choose **New project → Framing → Active speaker** for a wide interview. The local YuNet model samples faces at six frames per second. ClipForge compares mouth movement with surrounding skin movement during audible passages. It waits for sustained activity and cuts to the other face when the evidence is clear. The tracker uses short-lived positions and image patches in memory. No face profiles are saved. Side views, overlapping voices, background sound and off-camera speech can lead to incorrect choices. Already vertical footage bypasses this analysis.

Under **Trim**, **Find and remove pauses** scans the first audio track in 10 ms blocks. Gaps of at least 700 ms below −40 dBFS between audible sections keep 150 ms on each side. No audio or a completely quiet track produces no cuts. Review quiet speech and intentional pauses before exporting. The timeline retains original timestamps and shows the new duration. Restore one pause or all of them, or undo the scan. Export shifts video, audio and editable captions together. The original remains in the library. Open it to recover removed material after saving.

For the API, send `cuts` as ordered, non-overlapping objects with `start` and `end` in seconds on the original clip. Use the matching revision and keep at least 0.5 seconds. The editor clips these intervals to the trim range. Set `style.motion` to `still` (default), `fade` or `pop` for all editable captions. Use **Edit captions** first if the source has generated subtitles.

### Per-Video Whisper Prompt & Caption Corrections

When submitting directly via `POST /jobs`, you can pass optional glossary fields. ClipForge saves them under `cache/<video_id>/` as `glossary.local.json` for local processing or `glossary.json` for Groq.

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
.venv/bin/python -m unittest discover -s tests
npm --prefix frontend test
npm --prefix frontend run typecheck
npm --prefix frontend run build
npm --prefix frontend run lint
```

### Caching & Disk Management

- Downloads and per-chunk Whisper transcripts are cached under `cache/<video_id>/` (keyed by transcription settings hash); temporary audio chunks and temp files are removed automatically after each job.
- Keep the `.ready/` records and ASS files with each job. Temporary exports go into `.staging/`. New non-YouTube sources live in `source/`. Export names are immutable. Keep the original download for future Cinema Frame renders. Delete old folders only after checking that no jobs, uploads or future edits need them.

---

## 9. Linux / Windows Note

Both export paths use the same FFmpeg binary and encoder settings. Auto mode runs a small test encode. If hardware initialization fails during rendering, ClipForge retries once with libx264. Filter and input errors remain visible.

1. Install FFmpeg with `libass` (most distro packages include it) and a local font such as `fonts-dejavu-core` or `fonts-noto-core`.
2. Set `CAPTION_FONT=DejaVu Sans` (or another installed font) in `.env`.
3. Set `VIDEO_ENCODER=libx264` in `.env` for CPU encoding. Keep `ffprobe` on PATH.

---

## 10. Troubleshooting

| Symptom | Cause & Fix |
| --- | --- |
| `Error 403: access_denied` ("has not completed the Google verification process") | App is in **Testing** mode and your email is missing from **Test users**. Add every channel owner's email under **Google Auth Platform → Audience → Test users** and click **Save** (Step 5.4). |
| `redirect_uri_mismatch` | The Authorized Redirect URI in Google Cloud Console does not exactly match `YOUTUBE_REDIRECT_URI` (default `http://localhost:8000/youtube/callback`, no trailing slash). |
| `invalid_grant` / sign-in stops working after ~7 days | Testing credentials may have expired. Reconnect the intended account. |
| `YouTube daily upload limit reached` (`uploadLimitExceeded`) | Check the channel's upload limit in YouTube Studio before retrying. |
| `YouTube API daily quota exceeded` (`quotaExceeded`) | Check project usage in Google Cloud. Wait for the quota to reset or request more quota. |
| `Burned-in captions require FFmpeg with libass support` | Install `ffmpeg-full` (`brew install ffmpeg-full`), set `FFMPEG_PATH` in `.env`, or disable captions for the job. |
| `yt-dlp` warning about missing JS runtime or HTTP `403` | Ensure `node` (or `deno`/`bun`/`quickjs`) is installed and on `PATH`, and upgrade `yt-dlp`: `source .venv/bin/activate && pip install -U yt-dlp`. |
| `GROQ_API_KEY is not set` | Create `.env` from `.env.example`, set `GROQ_API_KEY`, and restart Uvicorn. |
| `Face detection model not found` | Confirm `app/assets/face_detection_yunet_2023mar.onnx` exists, or set `SMART_FRAMING=false`. |
| `h264_videotoolbox` encoder error | Set `VIDEO_ENCODER=libx264` (see Section 9). |
| Clips/channels don't load in the browser | Confirm backend is running on port `8000`, frontend is on `http://localhost:5173` (or `http://127.0.0.1:5173`), and `VITE_API_BASE` matches. |

---

## 11. Open-Source Pre-Push Checklist

Before publishing a fork or pushing changes:

- Run `git status` and confirm `.env`, `.secrets/`, `client_secret*.json`, `youtube_tokens.json`, `jobs/`, and `cache/` are **not** listed or staged.
- Review any personal notes/docs (such as local channel-memory markdown files) and exclude them from public commits.
- Confirm `.env.example` contains placeholders only.

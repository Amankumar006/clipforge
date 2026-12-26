# ClipForge

Turn a spoken video into vertical clips you can review, caption and export. ClipForge runs a FastAPI backend and a React editor on your computer. It uses Groq for transcription, clip selection and optional publishing drafts.

[Setup guide](setup.md) · [API reference](setup.md#api-endpoints) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE)

## From a video to a Short

1. Paste a supported URL for a video you have permission to process. ClipForge downloads the source with yt-dlp, transcribes the audio and ranks candidate moments. Selection requires speech.
2. Choose the framing before generating clips. Enable captions for spoken material or leave them off when subtitles are already part of the picture.
3. Review the cuts in the editor. Download a 1080 × 1920 MP4 or render a separate copy with a logo, handle or cinema frame.
4. Optionally connect a YouTube channel, draft metadata and review the destination, file and visibility. Publishing requires a separate action.

| Framing | Best fit | What happens |
| --- | --- | --- |
| Smart | Interviews and talking heads | Tracks faces locally with YuNet and falls back to a blurred background when needed. |
| Full picture | Wide shots, screen recordings and embedded subtitles | Keeps the entire image visible over a blurred background. |
| Center crop | A subject that stays in the middle | Uses a fixed vertical crop without face detection. |

## Run locally

Use Python 3.12, Node.js 22.12 or newer, npm, FFmpeg with libass and libx264, and ffprobe. The commands below use a macOS or Linux shell. See the [installation guide](setup.md#1-prerequisites) for FFmpeg and platform details.

```sh
git clone https://github.com/Amankumar006/clipforge.git
cd clipforge
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
npm --prefix frontend ci
cp -n .env.example .env
```

Set `GROQ_API_KEY` in `.env` to your [Groq API key](https://console.groq.com/). You can start the editor and run the tests without a key. Generating clips requires a key. YouTube credentials are optional.

Start the backend in the same terminal.

```sh
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

In another terminal at the repository root, start the editor.

```sh
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Open [the editor](http://localhost:5173) or [the local API docs](http://localhost:8000/docs). Use one backend process. The default input limit is 60 minutes. Start with a short, speech-heavy recording to check the workflow.

## Data and permissions

**Keep the app on loopback.** It is a single-user tool with no login in front of the API. Anyone who can reach the API could start jobs or use connected accounts.

| Destination | Data |
| --- | --- |
| Your computer | Source downloads, transcripts and clips under `cache/` and `jobs/`. Credentials, branding assets and upload history under `.secrets/`. |
| Source host | Requests for the video URL and media, made by yt-dlp. |
| Groq | Audio chunks, transcripts, prompts and any context or examples used in drafting. Provider limits and fees may apply. |
| Google and YouTube | Optional OAuth connection, channel and schedule lookups, and the video and metadata you submit for upload. |

Review rights, captions and generated claims before publishing. The project license covers ClipForge code. It does not grant permission to reuse other people's media, logos or fonts. See [third-party notices](THIRD_PARTY_NOTICES.md) for the included face model.

## Development

Run `make check` after installing dependencies and activating the virtual environment. Tests use temporary media and mocked publishing services. No live channel or model account is needed.

- [Application and routes](app/application.py) wire the API to the [job pipeline](app/pipeline.py).
- [Media and publishing services](app/services/) handle selection, rendering, branding, metadata and uploads.
- [React components](frontend/src/components/) use [shared hooks](frontend/src/hooks/) for state and polling.
- [Backend tests](tests/) and [frontend tests](frontend/tests/) cover failure recovery, media identity and publishing behavior.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the individual checks and how to submit changes.

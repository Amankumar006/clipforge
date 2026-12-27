![ClipForge — turn spoken video into vertical clips](docs/banner.svg)

# ClipForge

Review, caption and export vertical clips in a local React editor. A FastAPI backend processes video on your computer and sends audio and text to Groq for transcription, clip selection and optional publishing drafts.

[Quick start](#run-locally) · [Offline demo](docs/demo.md) · [Setup](setup.md) · [API](setup.md#api-endpoints) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE)

## See the two framing modes

![Two synchronized six-second renders showing a solar eclipse with captions. Center crop is on the left and full picture is on the right.](docs/render.webp)

**Center crop** fills the screen on the left. **Full picture** keeps the landscape visible on the right. Both previews come from the same original animation with prepared caption timings. [View still frames or render the MP4s offline](docs/demo.md).

## Try the studio

Open **Solar eclipse** in the clip library to practice without a key. ClipForge generates this silent sample locally on first use.

1. Drag across the filmstrip to seek. Drag the violet handles to trim, or enter start and end times under **Trim**.
2. Select a caption timestamp to jump there. Change its text or timing, split it at the playhead, or add a new line in a gap. **Style** controls size, color and position. Undo and redo keep up to 50 changes.
3. Choose **Export → Render and save copy**. Review the saved 1080 × 1920 MP4 before downloading, branding or scheduling it. Reopen saved edits from **All projects**.

Edits stay in memory until exported. For generated clips with burned subtitles, choose **Edit captions** to rebuild the preview from the original source. Keep the source and the hidden `.editor/` files with the job. Removing these files can prevent later caption replacement. Branded or imported videos can have text permanently embedded in the image. A new caption track goes over that image.

## From a video to a Short

1. Choose **New project** and paste a supported URL for a video you have permission to process. ClipForge downloads the source with yt-dlp, transcribes the audio and ranks candidate moments. Selection requires speech.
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
python3 start.py
```

The launcher creates a virtual environment, installs dependencies and starts both servers. It creates `.env` only if missing. Open [the editor](http://127.0.0.1:5173) or [the local API docs](http://127.0.0.1:8000/docs). Press Ctrl+C to stop both.

To generate clips from a URL, set `GROQ_API_KEY` in `.env` using your [Groq API key](https://console.groq.com/) and restart. Start with a short, speech-heavy recording. The default input limit is 60 minutes. YouTube credentials are optional.

To try the renderer without credentials, run these commands from the cloned repository.

```sh
python3 start.py --install-only
.venv/bin/python -m examples.demo
```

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

See the [release notes](CHANGELOG.md) and [CONTRIBUTING.md](CONTRIBUTING.md) for the individual checks and how to submit changes.

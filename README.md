![ClipForge — turn spoken video into vertical clips](docs/banner.svg)

# ClipForge

Review, caption and export vertical clips in a local React editor. Choose local Whisper and on-device highlight scoring or use Groq for cloud transcription and ranking. The FastAPI backend renders clips on your computer.

[Quick start](#run-locally) · [Offline demo](docs/demo.md) · [Setup](setup.md) · [API](setup.md#api-endpoints) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE)

## See the two framing modes

![Two synchronized six-second renders showing a solar eclipse with captions. Center crop is on the left and full picture is on the right.](docs/render.webp)

**Center crop** fills the screen on the left. **Full picture** keeps the landscape visible on the right. Both previews come from the same original animation with prepared caption timings. [View still frames or render the MP4s offline](docs/demo.md).

## Try the studio

Open **Solar eclipse** in the clip library to practice without a key. ClipForge generates this silent sample locally on first use.

1. Drag across the filmstrip to seek. Drag the violet handles to trim, or enter start and end times under **Trim**.
2. Select a caption timestamp to jump there. Change its text or timing, split it at the playhead, or add a new line in a gap. **Style** controls size, color, position and animation. Choose **Fade** for a soft entrance and exit or **Pop** for a brief scale effect. Undo and redo keep up to 50 changes.
3. Choose **Export → Render and save copy**. Review the saved 1080 × 1920 MP4 before downloading, branding or scheduling it. Reopen saved edits from **All projects**.

For clips with speech, choose **Trim → Find and remove pauses**. The orange bands mark skipped sections on the original timeline. Press play to preview your cut. Restore individual pauses or choose **Restore all pauses** before exporting. This leaves the silent sample unchanged.

Edits stay in memory until exported. For generated clips with burned subtitles, choose **Edit captions** to rebuild the preview from the original source. Keep the source and the hidden `.editor/` files with the job. Removing these files can prevent later caption replacement. Branded or imported videos can have text permanently embedded in the image. A new caption track goes over that image.

## Add B-roll and background music

1. Move the playhead to the insertion point and open **Tracks**. For a generated clip with captions, choose **Edit captions** before adding B-roll.
2. Choose **Add B-roll** for a muted MP4 or MOV, or **Add music** for a WAV, MP3 or M4A file you have permission to use. Imports stay on this computer. ClipForge caches the first two minutes of each file, up to 256 MiB per upload.
3. Drag a track item or focus it and use the arrow keys for 0.1 second adjustments. **Start** and **End** position it on the original timeline. **File in** chooses where to start reading the imported file. Choose full frame or a top corner inset for B-roll.
4. Mix original audio and music separately. The fade control affects both ends of each music item. Enter a preset name and choose **Save preset** to reuse the levels, fades and caption style across projects in this browser.
5. Preview and choose **Export → Render and save copy**. You can keep adjusting the original timeline until you leave the clip. The saved MP4 combines the media tracks. Its generated captions remain editable when the clean copy is available.

Each timeline accepts eight media items total. Items on different tracks can overlap. Removing pauses shortens the timeline and keeps inserted media playing continuously over the joins. [More about timing and local storage](setup.md#studio-media-tracks)

## Find highlights on your computer

Run `python3 start.py --local` to install the optional CPU transcription engine, fetch any missing model weights and start the app. After installation you can restart with `python3 start.py`.

1. Choose **New project → Local file** and select an MP4 or MOV with speech, up to 2 GiB. File imports always use Local Whisper. For a supported online video, select **Video URL → Local Whisper**.
2. Pick framing and captions, then choose **Generate clips**. ClipForge finds candidate passages and removes overlapping or repetitive selections.
3. Open a clip and select its score to see the opening, detail, pacing and finish breakdown. Scores describe the original passage. They do not predict views or update after manual edits.

Local file transcription and scoring work offline after setup. A URL still contacts the source host. [See model choices, limitations and storage](setup.md#local-whisper).

## From a video to a Short

1. Choose **New project** and paste a supported URL for a video you have permission to process. ClipForge downloads the source with yt-dlp, transcribes the audio and ranks candidate moments. Selection requires speech.
2. Choose the framing before generating clips. Enable captions for spoken material or leave them off when subtitles are already part of the picture.
3. Review the cuts in the editor. Download a 1080 × 1920 MP4 or render a separate copy with a logo, handle or cinema frame.
4. Optionally connect a YouTube channel, draft metadata and review the destination, file and visibility. Publishing requires a separate action.

| Framing | Best fit | What happens |
| --- | --- | --- |
| Smart | Interviews and talking heads | Tracks faces locally with YuNet and falls back to a blurred background when needed. |
| Active speaker | Conversations with multiple visible faces | Uses YuNet facial landmarks, mouth motion and audio levels to switch the crop between speakers. |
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

To use Groq, set `GROQ_API_KEY` in `.env` using your [Groq API key](https://console.groq.com/) and restart. Start with a short, speech-heavy recording. The default input limit is 60 minutes. YouTube credentials are optional.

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
| Model host | The optional local setup downloads model files from Hugging Face. |
| Groq | Cloud processing sends audio and prompts for transcription and transcript text for ranking. Requesting a publishing draft sends text and context even for locally generated clips. Provider limits and fees may apply. |
| Google and YouTube | Optional OAuth connection, channel and schedule lookups, and the video and metadata you submit for upload. |

Review rights, captions and generated claims before publishing. The project license covers ClipForge code. It does not grant permission to reuse other people's media, logos or fonts. See [third-party notices](THIRD_PARTY_NOTICES.md) for the included face model.

## Development

Run `make check` after installing dependencies and activating the virtual environment. Tests use temporary media and mocked publishing services. No live channel or model account is needed.

- [Application and routes](app/application.py) wire the API to the [job pipeline](app/pipeline.py).
- [Media and publishing services](app/services/) handle selection, rendering, branding, metadata and uploads.
- [React components](frontend/src/components/) use [shared hooks](frontend/src/hooks/) for state and polling.
- [Backend tests](tests/) and [frontend tests](frontend/tests/) cover failure recovery, media identity and publishing behavior.

See the [release notes](CHANGELOG.md) and [CONTRIBUTING.md](CONTRIBUTING.md) for the individual checks and how to submit changes.

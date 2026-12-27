# Changelog

## 0.1.0 (unreleased)

First public source release candidate for macOS and Linux.

- Arrange B-roll and music on separate tracks, mix audio and save reusable caption and audio presets locally.
- Follow the active speaker in wide interviews with local face and mouth tracking.
- Preview and restore automatic pause cuts. Add fade or pop animations to editable captions.
- Import local MP4 and MOV files, transcribe on CPU with optional Whisper and inspect the score for each detected highlight.
- Edit clips in the responsive studio with a searchable library, filmstrip, trim controls, timed captions and undo.
- Export a separate MP4 and review it before downloading, branding or scheduling. A local sample needs no account.
- Start the API and editor together with `python3 start.py`. Existing configuration is preserved.
- Try [two vertical exports](docs/demo.md) with generated footage and timed captions, without connecting an account.
- Generate clips from spoken video with Groq transcription and ranking. Choose face tracking, center crop or the full picture.
- Review captions and clips, save branded copies and optionally schedule uploads to YouTube.
- Remove the unused Supabase client and declare the Node types used by the frontend tooling directly.

### Before upgrading

Back up local configuration, media and credentials privately. Use a single backend process on loopback. Reinstall with `python3 start.py --refresh` after switching versions. For a rollback, return to your previous source revision and reinstall its dependencies using that revision's setup guide.

### Known limits

Highlight selection requires speech. Local transcription needs the optional model setup. Cloud transcription and generated publishing drafts need a Groq key. Smart framing needs the bundled YuNet model. Caption rendering needs FFmpeg with libass. Uploads require your own Google OAuth configuration and are subject to channel limits.

See the [license](LICENSE), [third-party notices](THIRD_PARTY_NOTICES.md) and [security policy](SECURITY.md).

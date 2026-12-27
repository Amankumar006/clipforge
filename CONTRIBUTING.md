# Contributing to ClipForge

Start with the [local setup](README.md#run-locally). A Groq key and a connected YouTube account are unnecessary for development checks.

## Report an issue

Search existing issues first. For a new report, include the platform, Python and Node versions, FFmpeg build, framing mode, expected behavior and smallest reproducible example. Use generated footage or a short recording you own. Remove file paths, channel details, signed URLs, tokens and personal speech from diagnostics. Follow [SECURITY.md](SECURITY.md) for sensitive reports.

## Send a change

1. Fork the repository and create a focused branch from `main`.
2. Describe the user-visible behavior. Add a regression test for a bug or a small example for a new feature.
3. Keep network calls behind service boundaries. Use mocked transports for upload tests and temporary folders for media. Never connect a real channel during tests.
4. Activate the virtual environment and run `make check`. Run `git diff --check` and review the files you staged with `git diff --cached --stat`.
5. Open a pull request against `main`. Summarize the change, list checks that ran and call out anything you could not verify. Use sanitized screenshots for interface changes.

By submitting a contribution you agree to license it under the project's [MIT license](LICENSE). Document the source and license of any third-party assets.

## Individual checks

```sh
python -m pip check
python -m unittest discover -s tests -v
npm --prefix frontend test
npm --prefix frontend run typecheck
npm --prefix frontend run lint
npm --prefix frontend run build
```

Install FFmpeg, ffprobe, libass and libx264 to exercise the media integration tests. Check the test output for skipped cases. The frontend harness tests component handlers without a browser. For changes to keyboard or focus behavior, also check the modal in a browser with a fake upload endpoint.

## Project conventions

- Keep HTTP handlers in `app/routes/` and reusable logic in `app/services/` or `app/utils/`. Add shared request and response fields in both `app/models.py` and `frontend/src/types.ts`.
- Resolve clips through `resolve_clip` and publish new files through `stage_export`. Preserve the selected file and its source timing.
- Use the typed client in `frontend/src/api.ts` and shared hooks in `frontend/src/hooks/`. Abort or ignore stale responses after a selection changes.
- Keep private examples under `.secrets/`. Use placeholders for configuration in version control.

## Continuous integration

The [CI workflow](.github/workflows/ci.yml) runs Backend and Frontend checks for pushes and pull requests targeting `main`. It installs dependencies on clean Ubuntu runners, tests the renderer with the [offline example](docs/demo.md) and checks that both local servers start. Successful pushes include an `editor-screenshots` artifact with desktop and mobile views for seven days.

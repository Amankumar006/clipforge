# Render your first clips without an API key

Install the [prerequisites](../setup.md#1-prerequisites) and run these commands from the repository root. Installation needs package registry access. The demo itself runs offline.

```sh
python3 start.py --install-only
.venv/bin/python -m examples.demo
```

The last line prints a new directory under `cache/`. Each run keeps its own files. Open `source.mp4` to see the original six-second landscape scene. Compare the two captioned H.264 exports, each 1080 × 1920 at 24 fps.

| Center crop at 1.3 seconds | Full picture at 3 seconds |
| --- | --- |
| ![The moon moving across the sun above a lake](center.jpg) | ![The entire landscape with a blurred background during totality](full.jpg) |
| `center/clip1.mp4` | `full/clip1.mp4` |

The [scene generator](../examples/sky.mjs) draws a silent animation. The [demo](../examples/demo.py) supplies word timings and a six-second selection to the same [renderer](../app/services/render.py) used by the app. It checks the codec, dimensions, duration and caption file. Downloads, transcription, AI ranking and YouTube publishing are outside this example.

To try another caption, change the nine words in `text` in the demo and run it again. Each group of three words gets two seconds on screen.

# Third-party notices

## YuNet face detector

ClipForge includes [face_detection_yunet_2023mar.onnx](app/assets/face_detection_yunet_2023mar.onnx) for local smart framing.

- Source model and documentation at [OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet)
- [Model checksum published by OpenCV](https://huggingface.co/opencv/face_detection_yunet/blob/main/face_detection_yunet_2023mar.onnx)
- SHA-256 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`
- Copyright © 2020 Shiqi Yu. The [model's MIT notice](app/assets/YUNET-LICENSE.txt) must stay with redistributed copies.

## Runtime dependencies

Python packages are listed in [requirements.txt](requirements.txt). Frontend packages are listed in [package.json](frontend/package.json) and resolved in [package-lock.json](frontend/package-lock.json). Each dependency retains its own license.

Install FFmpeg, ffprobe and system fonts separately. This source tree does not bundle those executables or font files. Review the terms of your specific build if you distribute a packaged application.

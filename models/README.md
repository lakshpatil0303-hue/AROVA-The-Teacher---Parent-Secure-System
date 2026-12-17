# Face models

Four small ONNX neural networks, run locally with ONNX Runtime (no internet needed at
runtime, nothing is sent to any cloud service):

| file | what it is | size |
|---|---|---|
| `det_500m.onnx`  | SCRFD-500M face detector with 5 facial landmarks | 2.5 MB |
| `w600k_mbf.onnx` | MobileFaceNet / ArcFace face-embedding network trained on WebFace600K | 13.6 MB |
| `2.7_80x80_MiniFASNetV2.onnx` | Passive anti-spoofing (photo / screen detector), face crop at 2.7x zoom | 1.7 MB |
| `4_0_0_80x80_MiniFASNetV1SE.onnx` | Passive anti-spoofing, face crop at 4x zoom (averaged with the one above) | 1.7 MB |

Sources:
- detector + recogniser: InsightFace `buffalo_sc` model pack
  (https://github.com/deepinsight/insightface/releases/tag/v0.7)
- anti-spoofing: MiniFASNet from Minivision's Silent-Face-Anti-Spoofing
  (https://github.com/minivision-ai/Silent-Face-Anti-Spoofing), ONNX conversion from
  https://github.com/QingHeYang/Silent-Face-Anti-Spoofing-onnx. The upstream project is
  documented as Apache-2.0; check the licence yourself before any commercial use.

## Licence — please read

InsightFace's pretrained models are provided for **non-commercial / research use
only**. That covers a college project, coursework and demos. If AROVA is ever
deployed commercially, replace these two files with commercially-licensed
models (for example OpenCV Zoo's YuNet + SFace, Apache-2.0). Only
`services/face_service.py` (the `_Engine` class) needs to change.
(The InsightFace restriction applies to the first two files above.)

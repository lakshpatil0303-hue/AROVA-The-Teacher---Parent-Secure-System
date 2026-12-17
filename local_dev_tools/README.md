# Local dev tools — NOT used by the deployed web app

These scripts predate the browser-based face capture flow (`face_scan.html` /
`face_register.html`, backed by `services/face_service.py`). They open your
**local machine's webcam directly** via `cv2.VideoCapture(0)` and show a
desktop GUI window via `cv2.imshow(...)`.

They will crash immediately on any server/host, because a server has no
camera attached and no display to show a window on. Nothing in `app.py` or
`routes/` imports these anymore — they're kept here only as optional
standalone tools you can run manually on your own laptop for quick testing:

```
python local_dev_tools/face_detect.py
```

Running these requires the non-headless OpenCV build
(`pip install opencv-contrib-python`, not the `-headless` variant used by the
deployed app) since they need `cv2.imshow` support.

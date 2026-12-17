"""Safe decoding of browser-sent camera frames.

A tiny JPEG can claim enormous dimensions (a "decompression bomb"): a 3 MB file
decodes to a ~770 MB image and ~1.8 GB of RAM. We read only the header first and
refuse anything bigger than a real webcam frame.
"""

import io
import base64

import cv2
import numpy as np
from PIL import Image

MAX_FRAME_PIXELS = 8_300_000        # ~4K UHD; real webcam frames are 0.3-2 MP
MIN_SIDE = 32
ALLOWED_FORMATS = {"JPEG", "PNG"}


def decode_data_url(image_data):
    """Returns a BGR frame, or None if the data is missing, corrupt, the wrong
    type, or suspiciously large."""
    try:
        if not isinstance(image_data, str) or "," not in image_data:
            return None
        raw = base64.b64decode(image_data.split(",", 1)[1])
        if not raw:
            return None

        with Image.open(io.BytesIO(raw)) as im:          # header only - no pixel decode
            if im.format not in ALLOWED_FORMATS:
                return None
            w, h = im.size
        if w * h > MAX_FRAME_PIXELS or min(w, h) < MIN_SIDE:
            return None

        return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None

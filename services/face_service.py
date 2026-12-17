"""Deep-learning face pipeline for AROVA.

Two neural networks, both run locally through ONNX Runtime (no cloud calls,
no GPU needed, nothing to train):

  * SCRFD (det_500m.onnx)   - finds faces and 5 facial landmarks
                              (2 eyes, nose tip, 2 mouth corners)
  * MobileFaceNet / ArcFace (w600k_mbf.onnx) - turns an aligned face into a
                              512-number "embedding". Two photos of the same
                              person land close together (high cosine
                              similarity); different people land far apart.

Why this replaced the old OpenCV LBPH recogniser:
  - LBPH compared raw pixel texture, so lighting/pose/distance changes broke
    it, and it had to be re-trained whenever anyone registered or was deleted.
  - Embeddings from a network trained on ~600K identities are far more robust
    to lighting and pose, and there is nothing to re-train: registering a
    person just stores their embeddings, deleting them just deletes a folder.

What is stored per parent: `faces/<phone>/embeddings.npy` (a handful of
512-number vectors) + `meta.json`. No face photographs are kept.

MODEL LICENCE NOTE: the InsightFace `buffalo_sc` pretrained weights bundled in
models/ are released for NON-COMMERCIAL / research use. That is fine for a
college project or demo; for a commercial deployment swap in commercially
licensed models (e.g. OpenCV Zoo's YuNet + SFace, Apache-2.0) - only this file
needs to change.
"""

import os
import json
import shutil
import threading
import time

import cv2
import numpy as np
import onnxruntime as ort


# ----------------------------------------------------------------------------
# Paths & tunables (all overridable with environment variables)
# ----------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FACES_DIR = os.path.join(BASE_DIR, "faces")
MODELS_DIR = os.path.join(BASE_DIR, "models")
DET_MODEL_PATH = os.path.join(MODELS_DIR, "det_500m.onnx")
REC_MODEL_PATH = os.path.join(MODELS_DIR, "w600k_mbf.onnx")
# Passive anti-spoofing (photo / screen detection): two MiniFASNet models that
# look at the face at different zoom levels; their answers are averaged.
LIVENESS_MODELS = [
    (2.7, os.path.join(MODELS_DIR, "2.7_80x80_MiniFASNetV2.onnx")),
    (4.0, os.path.join(MODELS_DIR, "4_0_0_80x80_MiniFASNetV1SE.onnx")),
]


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


# Cosine similarity needed to accept "this is the registered person".
MATCH_THRESHOLD = _env_float("FACE_MATCH_THRESHOLD", 0.40)

# Passive liveness: minimum AVERAGE probability (over the last few frames) that
# the face is a REAL live face rather than a printed photo or a screen. In
# testing, real faces scored 0.75-1.00 (a blurry low-res one ~0.81) and a
# well-lit printed photo held close scored 0.54-0.65. Averaging several frames
# stops one noisy frame from rejecting a real person. Lower it if real users are
# rejected in poor light; raise it if spoofs get through. Watch `live=` in the
# [verify] log lines.
LIVENESS_ENABLED = os.environ.get("FACE_LIVENESS_ENABLED", "true").lower() != "false"
LIVENESS_MIN = _env_float("FACE_LIVENESS_MIN", 0.75)

# Registration
SAMPLES_PER_USER = 6            # good frontal samples collected per person
MIN_SAMPLES_TO_FINISH = 4
DET_SCORE_MIN = 0.60            # detector confidence for an enrolment sample
MIN_FACE_WIDTH_RATIO = 0.15     # face width / frame width (too far away below this)
REG_FRONTAL_MAX = 0.14          # |nose offset| allowed while enrolling (near-frontal)
MIN_SHARPNESS = _env_float("FACE_MIN_SHARPNESS", 25.0)   # Laplacian variance
SAMPLE_CONSISTENCY_MIN = 0.35   # a new sample must look like the earlier ones

# Login
LOGIN_MIN_FACE_WIDTH_RATIO = 0.12
FRONTAL_MAX = _env_float("FACE_FRONTAL_MAX", 0.14)   # "looking at the camera"
TURN_MIN = _env_float("FACE_TURN_MIN", 0.20)         # "head turned" for the liveness challenge
TURN_MATCH_MIN = _env_float("FACE_TURN_MATCH_MIN", 0.30)  # identity floor while head is turned

_ARCFACE_TEMPLATE = np.array(
    [[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
     [41.5493, 92.3655], [70.7299, 92.2041]], dtype=np.float32)


# ----------------------------------------------------------------------------
# Detected-face container
# ----------------------------------------------------------------------------
class Face:
    __slots__ = ("bbox", "score", "kps")

    def __init__(self, bbox, score, kps):
        self.bbox = bbox          # (x1, y1, x2, y2) in original frame pixels
        self.score = float(score)
        self.kps = kps            # (5, 2): image-left eye, image-right eye, nose, image-left mouth, image-right mouth

    @property
    def width(self):
        return float(self.bbox[2] - self.bbox[0])

    @property
    def area(self):
        return float(max(0.0, self.bbox[2] - self.bbox[0]) * max(0.0, self.bbox[3] - self.bbox[1]))

    @property
    def yaw_offset(self):
        """Signed head-turn measure, independent of face size and distance:
        how far the nose tip sits from the midpoint of the eyes, in units of
        the distance between the eyes.

            ~0            looking straight at the camera
            > 0           nose displaced toward the RIGHT side of the image
                          == the person turned to THEIR OWN LEFT
            < 0           nose displaced toward the LEFT side of the image
                          == the person turned to THEIR OWN RIGHT

        A flat photograph cannot fake this: a nose sticking out of the face
        moves relative to the eyes when a real head turns, whereas a
        photograph that is tilted only squashes everything uniformly, which
        leaves this ratio unchanged."""

        xs = sorted([float(self.kps[0][0]), float(self.kps[1][0])])
        eye_dist = xs[1] - xs[0]
        if eye_dist < 1e-3:
            return 0.0
        return (float(self.kps[2][0]) - (xs[0] + xs[1]) / 2.0) / eye_dist


# ----------------------------------------------------------------------------
# Neural-network engine (loaded once, shared)
# ----------------------------------------------------------------------------
class _Engine:

    DET_SIZE = 640
    DET_THRESH = 0.5
    NMS_THRESH = 0.4
    STRIDES = (8, 16, 32)
    NUM_ANCHORS = 2

    def __init__(self):
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.log_severity_level = 3
        providers = ["CPUExecutionProvider"]
        self.det = ort.InferenceSession(DET_MODEL_PATH, opts, providers=providers)
        self.rec = ort.InferenceSession(REC_MODEL_PATH, opts, providers=providers)
        self.det_in = self.det.get_inputs()[0].name
        self.det_out = [o.name for o in self.det.get_outputs()]
        self.rec_in = self.rec.get_inputs()[0].name
        self._centers = {}
        self.live = [(scale, ort.InferenceSession(path, opts, providers=providers))
                     for scale, path in LIVENESS_MODELS]

    # -- detection -----------------------------------------------------------
    def _anchor_centers(self, h, w, stride):
        key = (h, w, stride)
        if key not in self._centers:
            c = np.stack(np.mgrid[:h, :w][::-1], axis=-1).astype(np.float32)
            c = (c * stride).reshape(-1, 2)
            c = np.stack([c] * self.NUM_ANCHORS, axis=1).reshape(-1, 2)
            self._centers[key] = c
        return self._centers[key]

    def detect(self, frame, thresh=None):
        thresh = self.DET_THRESH if thresh is None else thresh
        h, w = frame.shape[:2]
        size = self.DET_SIZE

        # Letterbox into a size x size canvas, keeping aspect ratio.
        scale = size / float(max(h, w))
        nw, nh = int(round(w * scale)), int(round(h * scale))
        canvas = np.zeros((size, size, 3), dtype=np.uint8)
        canvas[:nh, :nw] = cv2.resize(frame, (nw, nh))

        blob = cv2.dnn.blobFromImage(canvas, 1.0 / 128, (size, size), (127.5, 127.5, 127.5), swapRB=True)
        outs = self.det.run(self.det_out, {self.det_in: blob})

        boxes, scores, kpss = [], [], []
        for idx, stride in enumerate(self.STRIDES):
            s = outs[idx].reshape(-1)
            b = outs[idx + 3].reshape(-1, 4) * stride
            k = outs[idx + 6].reshape(-1, 10) * stride
            fh = fw = size // stride
            centers = self._anchor_centers(fh, fw, stride)
            keep = np.where(s >= thresh)[0]
            if keep.size == 0:
                continue
            c = centers[keep]
            bb = b[keep]
            boxes.append(np.stack([c[:, 0] - bb[:, 0], c[:, 1] - bb[:, 1],
                                   c[:, 0] + bb[:, 2], c[:, 1] + bb[:, 3]], axis=1))
            scores.append(s[keep])
            kk = k[keep].reshape(-1, 5, 2)
            kpss.append(kk + c[:, None, :])

        if not boxes:
            return []

        boxes = np.concatenate(boxes) / scale
        scores = np.concatenate(scores)
        kpss = np.concatenate(kpss) / scale

        order = scores.argsort()[::-1]
        kept = self._nms(boxes, scores, order)
        return [Face(tuple(boxes[i]), scores[i], kpss[i]) for i in kept]

    def _nms(self, boxes, scores, order):
        x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
        areas = (x2 - x1 + 1) * (y2 - y1 + 1)
        keep = []
        while order.size > 0:
            i = order[0]
            keep.append(i)
            xx1 = np.maximum(x1[i], x1[order[1:]])
            yy1 = np.maximum(y1[i], y1[order[1:]])
            xx2 = np.minimum(x2[i], x2[order[1:]])
            yy2 = np.minimum(y2[i], y2[order[1:]])
            inter = np.maximum(0.0, xx2 - xx1 + 1) * np.maximum(0.0, yy2 - yy1 + 1)
            iou = inter / (areas[i] + areas[order[1:]] - inter)
            order = order[np.where(iou <= self.NMS_THRESH)[0] + 1]
        return keep

    # -- passive liveness -----------------------------------------------------
    @staticmethod
    def _liveness_box(src_w, src_h, bbox, scale):
        """Expanded square-ish crop around the face, exactly as the model was trained."""
        x, y, box_w, box_h = bbox
        scale = min((src_h - 1) / box_h, min((src_w - 1) / box_w, scale))
        new_w, new_h = box_w * scale, box_h * scale
        cx, cy = box_w / 2 + x, box_h / 2 + y
        l, t, r, b = cx - new_w / 2, cy - new_h / 2, cx + new_w / 2, cy + new_h / 2
        if l < 0:
            r -= l; l = 0
        if t < 0:
            b -= t; t = 0
        if r > src_w - 1:
            l -= r - src_w + 1; r = src_w - 1
        if b > src_h - 1:
            t -= b - src_h + 1; b = src_h - 1
        return int(l), int(t), int(r), int(b)

    def liveness(self, frame, face):
        """Returns np.array([p_paper_photo, p_real, p_screen]) averaged over both models."""
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = face.bbox
        bbox = [x1, y1, x2 - x1, y2 - y1]
        total = np.zeros(3, dtype=np.float64)
        for scale, sess in self.live:
            l, t, r, b = self._liveness_box(w, h, bbox, scale)
            crop = cv2.resize(frame[t:b + 1, l:r + 1], (80, 80))
            # BGR, raw 0-255 (NOT scaled to 0-1, NOT converted to RGB): that is how the models were trained
            blob = crop.astype(np.float32).transpose(2, 0, 1)[None]
            out = sess.run(None, {sess.get_inputs()[0].name: blob})[0]
            e = np.exp(out - out.max(axis=1, keepdims=True))
            total += (e / e.sum(axis=1, keepdims=True))[0]
        return total / len(self.live)

    # -- recognition ---------------------------------------------------------
    @staticmethod
    def align(frame, face):
        m, _ = cv2.estimateAffinePartial2D(face.kps.astype(np.float32), _ARCFACE_TEMPLATE, method=cv2.LMEDS)
        if m is None:
            return None
        return cv2.warpAffine(frame, m, (112, 112), borderValue=0.0)

    def embed_aligned(self, aligned):
        blob = cv2.dnn.blobFromImage(aligned, 1.0 / 127.5, (112, 112), (127.5, 127.5, 127.5), swapRB=True)
        emb = self.rec.run(None, {self.rec_in: blob})[0].reshape(-1).astype(np.float32)
        n = np.linalg.norm(emb)
        return emb / n if n > 0 else emb


_engine = None
_engine_lock = threading.Lock()


def engine():
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = _Engine()
    return _engine


def preload():
    """Load the networks at startup so the first login isn't slow."""
    engine()


# ----------------------------------------------------------------------------
# Public helpers used by the routes
# ----------------------------------------------------------------------------
def detect_faces(frame):
    return engine().detect(frame)


def largest_face(faces):
    return max(faces, key=lambda f: f.area) if faces else None


def has_multiple_people(faces, main):
    """True if another clearly-visible face (>= half the main one's width) is in shot."""
    return any(f is not main and f.width >= 0.5 * main.width for f in faces)


def liveness_scores(frame, face):
    """[p_paper_photo, p_real, p_screen] for this face (see LIVENESS_MIN)."""
    return engine().liveness(frame, face)


def embed_face(frame, face):
    aligned = engine().align(frame, face)
    if aligned is None:
        return None, 0.0
    sharp = float(cv2.Laplacian(cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())
    return engine().embed_aligned(aligned), sharp


def kps_inside(face, frame_shape, margin=4):
    h, w = frame_shape[:2]
    return bool(np.all(face.kps[:, 0] > margin) and np.all(face.kps[:, 0] < w - margin)
                and np.all(face.kps[:, 1] > margin) and np.all(face.kps[:, 1] < h - margin))


def match_score(embedding, enrolled):
    """Mean of the best (up to 3) cosine similarities against the enrolled set.
    Using the top few rather than the single best resists one fluke sample."""
    sims = np.sort(enrolled @ embedding)[::-1]
    return float(sims[:3].mean())


# ----------------------------------------------------------------------------
# Enrolment storage
# ----------------------------------------------------------------------------
_enroll_cache = {}       # phone -> (mtime, embeddings)


def _person_dir(phone):
    return os.path.join(FACES_DIR, phone)


def _emb_path(phone):
    return os.path.join(_person_dir(phone), "embeddings.npy")


def has_enrollment(phone):
    return os.path.isfile(_emb_path(phone))


def load_enrollment(phone):
    path = _emb_path(phone)
    if not os.path.isfile(path):
        return None
    mtime = os.path.getmtime(path)
    cached = _enroll_cache.get(phone)
    if cached and cached[0] == mtime:
        return cached[1]
    arr = np.load(path).astype(np.float32)
    _enroll_cache[phone] = (mtime, arr)
    return arr


def delete_enrollment(phone):
    """Removes everything stored for `phone` (admin delete / failed registration)."""
    _enroll_cache.pop(phone, None)
    _pending.pop(phone, None)
    d = _person_dir(phone)
    if os.path.isdir(d):
        shutil.rmtree(d)


# ----------------------------------------------------------------------------
# Registration: collect good samples in memory, write them once at the end
# ----------------------------------------------------------------------------
_pending = {}            # phone -> {"embs": [np.ndarray], "rejects": int, "t": float}
_pending_lock = threading.Lock()
_PENDING_TTL = 1800


def _purge_pending():
    now = time.time()
    for k in [k for k, v in _pending.items() if now - v["t"] > _PENDING_TTL]:
        _pending.pop(k, None)


def reset_pending(phone):
    with _pending_lock:
        _pending[phone] = {"embs": [], "rejects": 0, "t": time.time()}


def pending_count(phone):
    p = _pending.get(phone)
    return len(p["embs"]) if p else 0


def add_registration_sample(phone, frame):
    """Validates one webcam frame and, if it is a good enrolment sample, keeps
    its embedding. Returns {"saved", "reason", "message", "count"}; `message`
    is written for the person sitting in front of the camera."""

    def result(saved, reason, message):
        return {"saved": saved, "reason": reason, "message": message, "count": pending_count(phone)}

    with _pending_lock:
        _purge_pending()
        pend = _pending.setdefault(phone, {"embs": [], "rejects": 0, "t": time.time()})
        pend["t"] = time.time()

    if pending_count(phone) >= SAMPLES_PER_USER:
        return result(True, None, "Enough samples captured")       # cap: don't grow without bound

    faces = detect_faces(frame)
    face = largest_face(faces)
    if face is None:
        return result(False, "no_face", "No face detected — face the camera in good light")
    if has_multiple_people(faces, face):
        return result(False, "multiple_faces", "Only one person should be in the picture")
    if face.score < DET_SCORE_MIN:
        return result(False, "low_confidence", "Face not clear — improve the lighting")
    if face.width < MIN_FACE_WIDTH_RATIO * frame.shape[1]:
        return result(False, "too_small", "Move closer to the camera")
    if not kps_inside(face, frame.shape):
        return result(False, "cut_off", "Keep your whole face inside the frame")
    if abs(face.yaw_offset) > REG_FRONTAL_MAX:
        return result(False, "not_frontal", "Look straight at the camera")

    # Enrol only a live face. Otherwise a photo or screen could be stored as the
    # parent's "face". (Single frame here: the page simply retries every moment.)
    if LIVENESS_ENABLED:
        _paper, real_p, _screen = (float(v) for v in liveness_scores(frame, face))
        if real_p < LIVENESS_MIN:
            return result(False, "not_live",
                          "This looks like a photo or a screen — please use your real face, in good light")

    emb, sharp = embed_face(frame, face)
    if emb is None:
        return result(False, "no_face", "Couldn't read your face — try again")
    if sharp < MIN_SHARPNESS:
        return result(False, "blurry", "Image is blurry — hold still and improve the lighting")

    with _pending_lock:
        embs = pend["embs"]
        if embs:
            sims = np.array(embs) @ emb
            if float(np.median(sims)) < SAMPLE_CONSISTENCY_MIN:
                pend["rejects"] += 1
                if pend["rejects"] >= 5:
                    # Probably the first sample was someone else walking past.
                    pend["embs"], pend["rejects"] = [], 0
                    return result(False, "restarted", "Restarting capture — only the person registering should be in view")
                return result(False, "different_person", "That doesn't look like the same person — only one person please")
        pend["rejects"] = 0
        embs.append(emb)

    return result(True, None, f"Captured {len(pend['embs'])}/{SAMPLES_PER_USER}")


def finalize_enrollment(phone):
    """Writes the collected embeddings to disk. Raises ValueError if there
    aren't enough consistent samples."""

    with _pending_lock:
        pend = _pending.get(phone)
        embs = list(pend["embs"]) if pend else []

    if len(embs) < MIN_SAMPLES_TO_FINISH:
        raise ValueError("Not enough clear face samples captured")

    arr = np.stack(embs).astype(np.float32)
    sims = arr @ arr.T
    n = len(arr)
    mean_sim = float((sims.sum() - n) / (n * (n - 1)))
    if mean_sim < SAMPLE_CONSISTENCY_MIN:
        raise ValueError("Captured faces were not consistent — please retry")

    d = _person_dir(phone)
    os.makedirs(d, exist_ok=True)
    np.save(_emb_path(phone), arr)
    with open(os.path.join(d, "meta.json"), "w") as f:
        json.dump({"model": "buffalo_sc/w600k_mbf", "samples": n,
                   "created": int(time.time()), "mean_intra_similarity": round(mean_sim, 3)}, f)

    _enroll_cache.pop(phone, None)
    with _pending_lock:
        _pending.pop(phone, None)
    return n

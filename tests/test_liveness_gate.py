"""Unit tests for the face-login liveness gate (no camera / photos needed:
the neural-network calls are replaced by stand-ins so the LOGIC is tested).

Run:   python -m unittest tests.test_liveness_gate -v
"""

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import face_service as fs      # noqa: E402
from services import face_login, rate_limit  # noqa: E402

PHONE = "9000099999"
FRAME = np.zeros((480, 640, 3), dtype=np.uint8)
EMB = np.ones(512, dtype=np.float32) / np.sqrt(512)


def fake_face(yaw=0.0):
    """A well-framed 230px face whose nose offset equals `yaw`."""
    kps = np.array([[280, 200], [360, 200], [320 + yaw * 80, 240], [290, 280], [350, 280]], dtype=np.float32)
    return fs.Face((200, 120, 430, 350), 0.95, kps)


class Scenario:
    """Patches the networks: which face is seen, how live it looks, who it matches."""
    def __init__(self):
        self.yaw, self.real, self.match = 0.0, 1.0, 1.0

    def install(self):
        fs.detect_faces = lambda frame: [fake_face(self.yaw)]
        fs.liveness_scores = lambda frame, face: np.array([(1 - self.real) / 2, self.real, (1 - self.real) / 2])
        fs.embed_face = lambda frame, face: (EMB, 100.0)
        fs.match_score = lambda emb, enrolled: self.match
        fs.load_enrollment = lambda phone: EMB[None, :]


class LivenessGateTests(unittest.TestCase):

    def setUp(self):
        self._saved = (fs.detect_faces, fs.liveness_scores, fs.embed_face, fs.match_score, fs.load_enrollment,
                       fs.LIVENESS_ENABLED)
        self.sc = Scenario()
        self.sc.install()
        fs.LIVENESS_ENABLED = True
        rate_limit.reset(face_login.lock_key(PHONE))
        rate_limit.reset(face_login.global_key(PHONE))
        self.token = face_login.start(PHONE)

    def tearDown(self):
        (fs.detect_faces, fs.liveness_scores, fs.embed_face, fs.match_score, fs.load_enrollment,
         fs.LIVENESS_ENABLED) = self._saved

    def step(self):
        return face_login.step(self.token, PHONE, FRAME)

    def test_live_face_progresses_through_every_phase_to_success(self):
        for _ in range(face_login.CENTER_FRAMES):
            r = self.step()
        self.assertEqual(r["phase"], "turn")
        direction = r["direction"]
        self.sc.yaw = (fs.TURN_MIN + 0.1) * (1 if direction == "left" else -1)
        for _ in range(face_login.TURN_FRAMES):
            r = self.step()
        self.assertEqual(r["phase"], "return")
        self.sc.yaw = 0.0
        for _ in range(face_login.RETURN_FRAMES):
            r = self.step()
        self.assertEqual(r["status"], "success")

    def test_matching_photo_is_stopped_even_though_identity_matches(self):
        self.sc.real = 0.60                       # photo-like liveness, identity still matches (1.0)
        r = None
        for _ in range(face_login.MAX_SPOOF_FRAMES - 1):
            r = self.step()
            self.assertEqual(r["status"], "continue")
            self.assertEqual(r["phase"], "center")            # never advances
            self.assertIn("Live face not detected", r["message"])
        r = self.step()
        self.assertEqual(r["status"], "failed")
        self.assertIn("photo or a screen", r["message"])

    def test_spoof_failures_count_toward_lockout(self):
        self.sc.real = 0.2
        for _ in range(face_login.MAX_FAILED_ATTEMPTS):
            token = face_login.start(PHONE)
            for _ in range(face_login.MAX_SPOOF_FRAMES):
                r = face_login.step(token, PHONE, FRAME)
            self.assertEqual(r["status"], "failed")
        self.assertTrue(face_login.is_locked(PHONE))

    def test_one_noisy_frame_does_not_reject_a_real_person(self):
        self.step(); self.step()                                  # two good frames
        self.sc.real = 0.50                                       # one bad frame ...
        r = self.step()                                           # ... average of last 3 = 0.83 -> still fine
        self.assertNotIn("Live face not detected", r["message"])

    def test_one_lucky_frame_does_not_admit_a_photo(self):
        self.sc.real = 0.60
        self.step(); self.step()
        self.sc.real = 0.95                                       # a single high-scoring frame
        r = self.step()                                           # average = 0.72 < 0.75 -> still rejected
        self.assertIn("Live face not detected", r["message"])

    def test_gate_can_be_switched_off_for_debugging(self):
        fs.LIVENESS_ENABLED = False
        self.sc.real = 0.0
        for _ in range(face_login.CENTER_FRAMES):
            r = self.step()
        self.assertEqual(r["phase"], "turn")

    def test_wrong_person_still_fails_even_if_live(self):
        self.sc.match = 0.0
        for _ in range(face_login.MAX_MISMATCH_FRAMES):
            r = self.step()
        self.assertEqual(r["status"], "failed")


if __name__ == "__main__":
    unittest.main(verbosity=2)

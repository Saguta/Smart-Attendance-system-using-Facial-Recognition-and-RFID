"""Face detection (YuNet) and recognition (SFace) with OpenCV. Only embeddings are kept, never photos."""
import base64
from functools import lru_cache
from threading import Lock

import cv2
import numpy as np

from app import config
from pipeline.threshold import MATCH_THRESHOLD


_lock = Lock()  # the OpenCV models must not be used by two requests at once


class FaceError(ValueError):
    pass


@lru_cache(maxsize=1)
def _models():
    det = config.MODELS_DIR / "face_detection_yunet_2023mar.onnx"
    rec = config.MODELS_DIR / "face_recognition_sface_2021dec.onnx"
    if not det.exists() or not rec.exists():
        raise FaceError("Face models are missing. Run setup.bat.")
    return (cv2.FaceDetectorYN.create(str(det), "", (320, 320), 0.85),
            cv2.FaceRecognizerSF.create(str(rec), ""))


def decode(data_url: str) -> np.ndarray:
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1])
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        img = None
    if img is None:
        raise FaceError("That picture could not be read.")
    return img


def embed(img: np.ndarray) -> np.ndarray:
    return analyse(img)[0]


def head_turn(face_row) -> float:
    """How far the nose sits to one side of the eyes, as a share of the eye distance.
    About 0 facing the camera, positive when the person turns to their own left."""
    right_eye, left_eye, nose = np.array(face_row[4:10], np.float32).reshape(3, 2)
    eyes = left_eye - right_eye
    return float(np.dot(nose - (left_eye + right_eye) / 2, eyes) / np.dot(eyes, eyes))


def analyse(img: np.ndarray):
    """(face template, head turn) for the one face in the picture."""
    scale = 640 / max(img.shape[:2])
    if scale < 1:
        img = cv2.resize(img, None, fx=scale, fy=scale)
    with _lock:
        detector, recognizer = _models()
        detector.setInputSize((img.shape[1], img.shape[0]))
        faces = detector.detect(img)[1]
        if faces is None:
            raise FaceError("No face found. Face the camera in good light.")
        if len(faces) > 1:
            raise FaceError("More than one face in the picture. One person at a time.")
        template = recognizer.feature(recognizer.alignCrop(img, faces[0])).astype(np.float32).ravel()
        return template, head_turn(faces[0])


def best_score(probe: np.ndarray, stored) -> float:
    """Highest cosine similarity between the live face and the student's enrolled faces."""
    norm = lambda v: v / np.linalg.norm(v)
    return float(max(np.dot(norm(probe), norm(np.frombuffer(b, np.float32))) for b in stored))

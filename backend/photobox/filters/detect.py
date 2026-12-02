"""Find people in a picture: faces (YuNet) and body poses (MoveNet MultiPose).

Both are small neural networks that run on the Pi's CPU through onnxruntime;
no picture leaves the photobox. The result is a list of :class:`Person` in
pixel coordinates of the given picture, the farthest (smallest) first, which
is also the order for painting costumes.

"left"/"right" always mean the side in the *picture*, not the person's own.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
from PIL import Image

MODELS_DIR = Path(__file__).resolve().parent / "models"
FACE_MODEL = "face_detection_yunet_2023mar_dynamic.onnx"
POSE_MODEL = "movenet_multipose_lightning.onnx"

FACE_SCORE = 0.7
FACE_OVERLAP = 0.3
POSE_SCORE = 0.2  # whole person
JOINT_SCORE = 0.3  # single joint, below it counts as not visible
MAX_SECOND_LOOKS = 6
SECOND_LOOK_SIZE = 192

Point = tuple[float, float]

# MoveNet's joints; its left/right are the person's own, so swapped here
JOINTS = (
    "nose", "eye_r", "eye_l", "ear_r", "ear_l", "shoulder_r", "shoulder_l", "elbow_r", "elbow_l",
    "wrist_r", "wrist_l", "hip_r", "hip_l", "knee_r", "knee_l", "ankle_r", "ankle_l",
)  # fmt: skip


@dataclass
class Person:
    """One person: the head always, the body joints as far as they are visible."""

    eye_l: Point
    eye_r: Point
    nose: Point
    mouth: Point
    size: float  # height of the face (chin to forehead) in pixels
    joints: dict[str, Point] = field(default_factory=dict)

    @property
    def angle(self) -> float:
        """Tilt of the head in degrees, clockwise."""
        return math.degrees(math.atan2(self.eye_r[1] - self.eye_l[1], self.eye_r[0] - self.eye_l[0]))

    @property
    def full(self) -> bool:
        """Is enough of the body visible for the costume, not only the face?"""
        return "shoulder_l" in self.joints and "shoulder_r" in self.joints


def letterbox(img: Image.Image, width: int, height: int) -> tuple[np.ndarray, float]:
    """RGB array of exactly width × height with the picture at the top left, and the scale used."""
    scale = min(width / img.width, height / img.height)
    size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
    canvas = Image.new("RGB", (width, height))
    canvas.paste(img.convert("RGB").resize(size, Image.Resampling.BILINEAR), (0, 0))
    return np.asarray(canvas), scale


def decode_faces(out: dict[str, np.ndarray], width: int, min_score: float = FACE_SCORE) -> np.ndarray:
    """YuNet's raw outputs → rows of x, y, w, h, 5 × (x, y), score; overlapping ones removed."""
    rows = []
    for stride in (8, 16, 32):
        cols = width // stride
        score = np.sqrt(np.clip(out[f"cls_{stride}"][0, :, 0], 0, 1) * np.clip(out[f"obj_{stride}"][0, :, 0], 0, 1))
        idx = np.nonzero(score >= min_score)[0]
        grid = np.stack([idx % cols, idx // cols], axis=1).astype(np.float32)
        box = out[f"bbox_{stride}"][0, idx]
        center = (grid + box[:, :2]) * stride
        size = np.exp(box[:, 2:]) * stride
        points = (out[f"kps_{stride}"][0, idx].reshape(-1, 5, 2) + grid[:, None]) * stride
        rows.append(np.concatenate([center - size / 2, size, points.reshape(-1, 10), score[idx, None]], axis=1))
    faces = np.concatenate(rows).astype(np.float64)
    faces = faces[np.argsort(-faces[:, 14])]
    keep: list[np.ndarray] = []
    for f in faces:
        if all(_overlap(f, k) < FACE_OVERLAP for k in keep):
            keep.append(f)
    return np.array(keep).reshape(-1, 15)


def _overlap(a: np.ndarray, b: np.ndarray) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return w * h / (a[2] * a[3] + b[2] * b[3] - w * h)


def face_to_person(f: np.ndarray) -> Person:
    """One row of :func:`decode_faces` → Person (YuNet lists the left one in the picture first)."""
    p = [(float(x), float(y)) for x, y in f[4:14].reshape(5, 2)]
    mouth = ((p[3][0] + p[4][0]) / 2, (p[3][1] + p[4][1]) / 2)
    return Person(p[0], p[1], p[2], mouth, float(f[3]))


def pose_to_joints(row: np.ndarray, width: float, height: float) -> dict[str, Point]:
    """One person of MoveNet's output → visible joints in pixels."""
    joints = {}
    for name, (y, x, score) in zip(JOINTS, row[:51].reshape(17, 3)):
        if score >= JOINT_SCORE:
            joints[name] = (float(x) * width, float(y) * height)
    return joints


def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def merge(faces: list[Person], poses: list[dict[str, Point]]) -> list[Person]:
    """Give every face its body; a body without a detected face gets a head from its joints."""
    people = list(faces)
    pairs = []
    for i, face in enumerate(faces):
        for j, pose in enumerate(poses):
            head = [pose[k] for k in ("nose", "eye_l", "eye_r") if k in pose]
            if not head:
                continue
            center = (sum(p[0] for p in head) / len(head), sum(p[1] for p in head) / len(head))
            distance = _dist(center, face.nose) / face.size
            if distance < 0.6:
                pairs.append((distance, i, j))
    used_faces: set[int] = set()
    used_poses: set[int] = set()
    for _, i, j in sorted(pairs):
        if i in used_faces or j in used_poses:
            continue
        used_faces.add(i)
        used_poses.add(j)
        faces[i].joints = poses[j]
    for j, pose in enumerate(poses):
        if j in used_poses or not {"nose", "eye_l", "eye_r", "shoulder_l", "shoulder_r"} <= pose.keys():
            continue
        eyes = _dist(pose["eye_l"], pose["eye_r"])
        shoulders = _dist(pose["shoulder_l"], pose["shoulder_r"])
        size = max(eyes * 2.3, shoulders * 0.5)
        nose, mid = pose["nose"], ((pose["eye_l"][0] + pose["eye_r"][0]) / 2, (pose["eye_l"][1] + pose["eye_r"][1]) / 2)
        if any(_dist(nose, f.nose) < 0.6 * max(size, f.size) for f in faces):
            continue  # second pose on the same head
        mouth = (nose[0] + (nose[0] - mid[0]) * 0.8, nose[1] + (nose[1] - mid[1]) * 0.8)
        people.append(Person(pose["eye_l"], pose["eye_r"], nose, mouth, size, pose))
    return sorted(people, key=lambda p: p.size)


def follow(faces: list[Person], poses: list[dict[str, Point]]) -> list[dict[str, Point]]:
    """Move slightly outdated bodies along with their faces (live view)."""
    result = []
    for pose in poses:
        near = [f for f in faces if "nose" in pose and _dist(f.nose, pose["nose"]) < 0.6 * f.size]
        if near:
            nose = min(near, key=lambda f: _dist(f.nose, pose["nose"])).nose
            dx, dy = nose[0] - pose["nose"][0], nose[1] - pose["nose"][1]
            pose = {k: (x + dx, y + dy) for k, (x, y) in pose.items()}
        result.append(pose)
    return result


def _input_size(img: Image.Image, size: int) -> tuple[int, int]:
    """Input for a network: the longer side is ``size``, both are multiples of 32."""
    ratio = size / max(img.size)
    return max(32, math.ceil(img.width * ratio / 32) * 32), max(32, math.ceil(img.height * ratio / 32) * 32)


class Detector:
    """Loads the models on first use; safe to call from several threads.

    On the Pi 4 more threads per network bring nothing, so it is one each.
    """

    def __init__(self, models_dir: Path = MODELS_DIR) -> None:
        self._dir = models_dir
        self._lock = threading.Lock()
        self._face = None
        self._pose = None

    @property
    def available(self) -> bool:
        """Models and onnxruntime installed? Without them there are simply no filters."""
        from importlib.util import find_spec

        return find_spec("onnxruntime") is not None and all((self._dir / m).is_file() for m in (FACE_MODEL, POSE_MODEL))

    def _load(self) -> None:
        with self._lock:
            if self._pose is None:
                self._open()

    def _open(self) -> None:
        import onnxruntime as ort  # heavy, only needed once a filter is used

        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.log_severity_level = 3
        providers = ["CPUExecutionProvider"]
        self._face = ort.InferenceSession(str(self._dir / FACE_MODEL), options, providers=providers)
        self._pose = ort.InferenceSession(str(self._dir / POSE_MODEL), options, providers=providers)

    def faces(self, img: Image.Image, size: int = 640) -> list[Person]:
        self._load()
        width, height = _input_size(img, size)
        data, scale = letterbox(img, width, height)
        blob = data[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32)  # BGR, 0–255
        names = [o.name for o in self._face.get_outputs()]
        rows = decode_faces(dict(zip(names, self._face.run(None, {"input": blob}))), width)
        rows[:, :14] /= scale
        return [face_to_person(r) for r in rows]

    def poses(self, img: Image.Image, size: int = 256) -> list[dict[str, Point]]:
        self._load()
        w, h = _input_size(img, size)
        data, scale = letterbox(img, w, h)
        rows = self._pose.run(None, {"input": data[None].astype(np.int32)})[0][0]
        return [pose_to_joints(r, w / scale, h / scale) for r in rows if r[55] >= POSE_SCORE]

    def detect(self, img: Image.Image, pose_size: int = 256) -> list[Person]:
        """Everybody in a photo. Slower but more thorough than the live view."""
        people = merge(self.faces(img), self.poses(img, pose_size))
        # The body network finds at most 6 people and misses small ones:
        # look again around the biggest faces without a body.
        for p in sorted((p for p in people if not p.full), key=lambda p: -p.size)[:MAX_SECOND_LOOKS]:
            x, y = p.nose
            if p.size > 0.42 * img.height or y + 1.2 * p.size > img.height:
                continue  # no shoulders in the picture
            box = (max(0, int(x - 2.5 * p.size)), max(0, int(y - 1.2 * p.size)),
                   min(img.width, int(x + 2.5 * p.size)), min(img.height, int(y + 6.5 * p.size)))  # fmt: skip
            poses = [
                {k: (px + box[0], py + box[1]) for k, (px, py) in pose.items()}
                for pose in self.poses(img.crop(box), SECOND_LOOK_SIZE)
            ]
            p.joints = next((q.joints for q in merge([replace(p, joints={})], poses) if q.nose == p.nose), {})
        return people

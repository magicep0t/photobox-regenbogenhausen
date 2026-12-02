"""Follow people in the live preview and tell the touch UI where the costumes go.

Two threads, because the Pi needs ~0.1 s to find faces but ~0.4 s for bodies:
one follows the faces, the other one looks for bodies in between. A body moves
along with its face until the next result. The threads only work while a
filter is chosen and somebody is watching.
"""

from __future__ import annotations

import io
import json
import logging
import threading
import time

from PIL import Image

from ..camera.base import FrameBuffer
from .detect import Detector, Person, follow, merge
from .library import Filter
from .place import head_matrix, place

log = logging.getLogger(__name__)

FACE_SIZE = 320
POSE_SIZE = 192
MAX_FPS = 10
IDLE_FPS = 4  # nobody in the picture
IDLE_BODY_SECONDS = 1.0  # look for bodies without a face only this often
BODY_PAUSE = 0.05  # leave some CPU to the faces
KEEP_SECONDS = 0.5  # a person is still drawn this long after being lost, against flicker


class Tracker:
    """Gives people the same number from picture to picture, so the UI can move costumes smoothly."""

    def __init__(self) -> None:
        self._next = 1
        self._known: dict[int, tuple[Person, float]] = {}

    def update(self, people: list[Person], now: float) -> list[tuple[int, Person]]:
        pairs = []
        for i, p in enumerate(people):
            for key, (old, _) in self._known.items():
                d = ((p.nose[0] - old.nose[0]) ** 2 + (p.nose[1] - old.nose[1]) ** 2) ** 0.5 / max(p.size, old.size)
                if d < 1.0:
                    pairs.append((d, i, key))
        ids: dict[int, int] = {}
        for _, i, key in sorted(pairs):
            if i not in ids and key not in ids.values():
                ids[i] = key
        for i in range(len(people)):
            if i not in ids:
                ids[i] = self._next
                self._next += 1
        self._known = {k: v for k, v in self._known.items() if now - v[1] < KEEP_SECONDS}
        self._known.update({ids[i]: (p, now) for i, p in enumerate(people)})
        return sorted(((k, p) for k, (p, _) in self._known.items()), key=lambda kp: kp[1].size)


class LiveFilter:
    def __init__(self, preview: FrameBuffer, detector: Detector) -> None:
        self.updates = FrameBuffer()  # JSON instead of JPEG, same waiting logic
        self._preview = preview
        self._detector = detector
        self._filter: Filter | None = None
        self._cond = threading.Condition()
        self._watchers = 0
        self._paused = 0
        self._stop = False
        self._picture: Image.Image | None = None  # newest small picture, for the body thread
        self._poses: list = []
        self._somebody = False
        self._threads: list[threading.Thread] = []

    # ---- control

    def use(self, preview: FrameBuffer) -> None:
        """The camera may have been replaced while starting."""
        self._preview = preview

    def start(self) -> None:
        for target in (self._follow_faces, self._find_bodies):
            t = threading.Thread(target=target, name=target.__name__, daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        for t in self._threads:
            t.join(timeout=3)
        self._threads = []

    def choose(self, filt: Filter | None) -> None:
        with self._cond:
            self._filter = filt
            self._cond.notify_all()
        if filt is None:
            self._publish(None, [], 1, 1)

    def watch(self, on: bool) -> None:
        with self._cond:
            self._watchers += 1 if on else -1
            self._cond.notify_all()

    def pause(self, on: bool) -> None:
        """During a photo the CPU belongs to the photo."""
        with self._cond:
            self._paused += 1 if on else -1
            self._cond.notify_all()

    @property
    def paused(self) -> bool:
        return self._paused > 0

    # ---- threads

    def _active(self) -> bool:
        return self._filter is not None and self._watchers > 0 and not self._paused

    def _wait(self) -> bool:
        """Sleep until there is something to do; False = the photobox shuts down."""
        with self._cond:
            if not self._active():
                self._poses = []
                self._picture = None
            self._cond.wait_for(lambda: self._stop or self._active())
            return not self._stop

    def _follow_faces(self) -> None:
        tracker = Tracker()
        seq = 0
        while self._wait():
            t0 = time.monotonic()
            filt = self._filter
            try:
                seq, jpeg = self._preview.wait_for_frame(seq)
                if jpeg is None or filt is None:
                    continue
                img = Image.open(io.BytesIO(jpeg))
                full = img.size
                img.draft("RGB", (FACE_SIZE, FACE_SIZE * full[1] // full[0]))  # fast: decodes a small version
                img = img.convert("RGB")
                with self._cond:
                    self._picture = img
                    self._cond.notify_all()
                faces = self._detector.faces(img, FACE_SIZE)
                people = merge(faces, follow(faces, self._poses))
                self._somebody = bool(people)
                tracked = tracker.update(people, time.monotonic())
                if self._active() and self._filter is filt:
                    self._publish(filt, tracked, *img.size)
            except Exception:
                log.exception("Live filter failed")
                time.sleep(2)
            time.sleep(max(0.0, 1 / (MAX_FPS if self._somebody else IDLE_FPS) - (time.monotonic() - t0)))

    def _find_bodies(self) -> None:
        while self._wait():
            with self._cond:
                self._cond.wait_for(lambda: self._stop or self._picture is not None, timeout=1)
                img, self._picture = self._picture, None
            if img is None:
                continue
            try:
                self._poses = self._detector.poses(img, POSE_SIZE)
            except Exception:
                log.exception("Body detection failed")
                time.sleep(2)
            time.sleep(BODY_PAUSE if self._somebody else IDLE_BODY_SECONDS)

    def _publish(self, filt: Filter | None, tracked: list[tuple[int, Person]], width: int, height: int) -> None:
        items = place(filt, [p for _, p in tracked], width, height) if filt else []
        # matrices for a picture of width 1, so the UI needs no sizes
        message = {
            "filter": filt.id if filt else None,
            "aspect": round(width / height, 4),
            "faces": [[k, [round(v / width, 6) for v in head_matrix(p)]] for k, p in tracked] if filt else [],
            "items": [[tracked[i][0], j, [round(v / width, 6) for v in m]] for i, j, m in items],
        }
        self.updates.publish(json.dumps(message, separators=(",", ":")).encode())

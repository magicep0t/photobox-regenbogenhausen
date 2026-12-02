import json
import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photobox import app as app_module
from photobox.app import create_app
from photobox.config import CameraConfig, Config
from photobox.filters import load_filters
from photobox.filters.detect import Person, decode_faces, follow, merge
from photobox.filters.library import TEMPLATES
from photobox.filters.live import Tracker
from photobox.filters.paint import paint
from photobox.filters.place import place

FILTERS_DIR = Path(__file__).resolve().parents[2] / "frontend/filters"


def person(x=500.0, y=200.0, size=80.0, joints=None) -> Person:
    """Looking straight at the camera, with the proportions of the head template."""
    u = size / 400
    return Person((x - 70 * u, y), (x + 70 * u, y), (x, y + 80 * u), (x, y + 150 * u), size, joints or {})


def body(x=500.0, y=280.0, s=0.5) -> dict:
    """Joints exactly as on the body template, scaled by s."""
    return {
        "shoulder_l": (x - 240 * s, y), "shoulder_r": (x + 240 * s, y),
        "hip_l": (x - 150 * s, y + 620 * s), "hip_r": (x + 150 * s, y + 620 * s),
        "elbow_l": (x - 300 * s, y + 300 * s), "wrist_l": (x - 600 * s, y + 300 * s),
    }  # fmt: skip


def at(m, u, v):
    a, b, c, d, e, f = m
    return (pytest.approx(a * u + c * v + e, abs=0.01), pytest.approx(b * u + d * v + f, abs=0.01))


# ---------------------------------------------------------------- library


def test_shipped_filters():
    filters = load_filters(FILTERS_DIR)
    assert list(filters) == ["nikolaus", "ruprecht", "krampus", "engel"]
    for f in filters.values():
        assert set(f.name) == {"en", "de"}
        assert (f.directory / "icon.png").is_file()
        anchors = {s.anchor for s in f.sprites}
        assert {"head", "body", "limb"} <= anchors
        for s in f.sprites:
            with Image.open(f.directory / s.file) as img:
                w, h = TEMPLATES[s.anchor]
                assert img.width / img.height == pytest.approx(w / h, rel=0.01), s.file


def test_broken_filter_is_left_out(tmp_path):
    for name, sprites in {
        "good": [{"file": "a.png", "anchor": "head"}],
        "no-picture": [{"file": "missing.png", "anchor": "head"}],
        "outside": [{"file": "../good/a.png", "anchor": "head"}],
        "no-joints": [{"file": "a.png", "anchor": "limb"}],
        "typo": [{"file": "a.png", "anchor": "head", "wenn": "full"}],
    }.items():
        (tmp_path / name).mkdir()
        Image.new("RGBA", (12, 14)).save(tmp_path / name / "a.png")
        (tmp_path / name / "filter.json").write_text(json.dumps({"name": {"en": "x", "de": "x"}, "sprites": sprites}))
    assert list(load_filters(tmp_path)) == ["good"]


# ---------------------------------------------------------------- detection results


def test_decode_faces_and_overlaps():
    out = {}
    for stride in (8, 16, 32):
        n = (64 // stride) ** 2
        for key, width in (("cls", 1), ("obj", 1), ("bbox", 4), ("kps", 10)):
            out[f"{key}_{stride}"] = np.zeros((1, n, width), np.float32)
    for cell, score in ((9, 0.9), (10, 0.8)):  # two neighbours see the same face
        out["cls_8"][0, cell] = out["obj_8"][0, cell] = score
        out["bbox_8"][0, cell] = [0, 0, math.log(4), math.log(4)]  # 32 px
    faces = decode_faces(out, 64)
    assert len(faces) == 1
    assert faces[0][:4].tolist() == pytest.approx([-8, -8, 32, 32])  # cell (1, 1) is the center


def test_merge_gives_every_face_its_body():
    near, far = person(300, 200, 100), person(700, 180, 50)
    pose = {"nose": (702, 190), **body(700, 240, 0.2)}
    people = merge([near, far], [pose])
    assert [p.size for p in people] == [50, 100]  # far ones first
    assert people[0].full and not people[1].full


def test_body_without_face_gets_a_head():
    pose = {"nose": (500, 210), "eye_l": (480, 200), "eye_r": (520, 200), **body()}
    people = merge([], [pose])
    assert len(people) == 1 and people[0].full
    assert merge([], [body()]) == []  # nobody without a head


def test_body_follows_its_face():
    pose = {"nose": (500.0, 216.0), "wrist_l": (400.0, 400.0)}
    moved = follow([person(530, 200)], [pose])[0]
    assert moved["wrist_l"] == pytest.approx((430, 400))


def test_tracker_keeps_numbers():
    t = Tracker()
    first = {p.nose[0]: i for i, p in t.update([person(100), person(600)], 0.0)}
    second = {p.nose[0]: i for i, p in t.update([person(620), person(110)], 0.1)}
    assert (second[110], second[620]) == (first[100], first[600])
    assert len(t.update([], 0.3)) == 2  # still drawn for a moment
    assert t.update([], 1.0) == []


# ---------------------------------------------------------------- placing


def test_head_only_when_close():
    f = load_filters(FILTERS_DIR)["engel"]
    anchors = lambda items: [(f.sprites[j].anchor, f.sprites[j].when) for _, j, _ in items]  # noqa: E731
    assert anchors(place(f, [person()], 1000, 800)) == [("head", "close"), ("head", "always")]
    full = anchors(place(f, [person(joints=body())], 1000, 800))
    assert ("body", "full") in full and ("head", "close") not in full
    # a face that fills the picture: no body, even if shoulders are guessed
    assert len(place(f, [person(size=500, joints=body())], 1000, 800)) == 2


def test_matrices_hit_the_person():
    f = load_filters(FILTERS_DIR)["nikolaus"]
    p = person(joints=body())
    found = {}
    for _, j, m in place(f, [p], 1000, 1000):
        found[(f.sprites[j].file, f.sprites[j].joints)] = m
    head = found[("head.png", ())]
    assert at(head, 530, 600) == p.eye_l and at(head, 670, 600) == p.eye_r and at(head, 600, 750) == p.mouth
    torso = found[("body.png", ())]
    assert at(torso, 1000, 500) == (500, 280) and at(torso, 1000, 1120) == (500, 590)
    arm = found[("forearm.png", ("elbow_l", "wrist_l"))]
    assert at(arm, 200, 200) == p.joints["elbow_l"] and at(arm, 200, 800) == p.joints["wrist_l"]
    assert ("boot.png", ("knee_l", "ankle_l")) not in found  # not visible


# ---------------------------------------------------------------- painting


class FakeDetector:
    available = True
    people: list = []

    def detect(self, img):
        return self.people

    faces = poses = lambda self, img, size=0: []


def test_paint_scales_to_the_photo():
    detector = FakeDetector()
    detector.people = [person(512, 384, 100)]  # in the small copy, 1024 px wide
    photo = Image.new("RGB", (2048, 1536), (0, 0, 255))
    assert paint(photo, load_filters(FILTERS_DIR)["nikolaus"], detector) == 1
    r, g, b = photo.getpixel((1024, 768 - 180))  # hat above the eyes
    assert r > 150 and b < 90
    assert photo.getpixel((1024, 768)) == (0, 0, 255)  # between the eyes: free
    assert photo.getpixel((100, 100)) == (0, 0, 255)


def test_costumes_leave_other_faces_free():
    detector = FakeDetector()
    back, front = person(400, 300, 100), person(520, 340, 130, body(520, 440, 0.6))
    detector.people = [back, front]  # the hat and hair of the front one reach into the other face
    filt = load_filters(FILTERS_DIR)["engel"]
    photo = Image.new("RGB", (1000, 800), (0, 0, 255))
    paint(photo, filt, detector)
    for p in (back, front):
        for x, y in (p.eye_l, p.eye_r, p.nose, p.mouth):
            r, g, b = photo.getpixel((round(x), round(y)))
            assert b > 200 and g < 60, (x, y)  # blue, at most with a little blush


def test_photo_with_filter(tmp_path, monkeypatch):
    detector = FakeDetector()
    monkeypatch.setattr(app_module, "Detector", lambda: detector)
    cfg = Config(
        photos_dir=tmp_path / "photos",
        frontend_dir=FILTERS_DIR.parent,
        camera=CameraConfig(driver="mock", preview_size=(320, 240), still_size=(640, 480)),
    )
    with TestClient(create_app(cfg)) as c:
        assert [f["id"] for f in c.get("/api/config").json()["filters"]] == ["nikolaus", "ruprecht", "krampus", "engel"]
        assert c.post("/api/filter", json={"id": "nope"}).status_code == 404
        assert c.post("/api/filter", json={"id": "krampus"}).json() == {"filter": "krampus"}
        # nobody in the picture: only the photo
        c.post("/api/capture")
        assert not (tmp_path / "photos/.originals").exists()
        detector.people = [person(320, 240, 80)]
        name = c.post("/api/capture").json()["name"]
        original = tmp_path / "photos/.originals" / name
        assert original.read_bytes() != (tmp_path / "photos" / name).read_bytes()
        assert len(c.get("/api/photos").json()) == 2  # originals stay out of the gallery
        # a filter that fails must not cost the photo
        detector.people = None
        assert c.post("/api/capture").status_code == 200
        assert not [p for p in (tmp_path / "photos").iterdir() if p.name.startswith(".capture")]
    with TestClient(create_app(cfg)) as c:  # kept after a restart
        assert c.get("/api/config").json()["filter"] == "krampus"
        assert c.post("/api/filter", json={"id": None}).json() == {"filter": None}

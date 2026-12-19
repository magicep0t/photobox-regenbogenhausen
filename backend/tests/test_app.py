import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photobox.app import create_app
from photobox.config import CameraConfig, Config, load_config


@pytest.fixture
def client(tmp_path: Path):
    cfg = Config(
        photos_dir=tmp_path / "photos",
        frontend_dir=tmp_path / "no-frontend",
        camera=CameraConfig(driver="mock", preview_size=(320, 240), still_size=(640, 480)),
    )
    with TestClient(create_app(cfg)) as c:
        yield c


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["camera"] == "mock"


def test_ui_config_defaults(client):
    body = client.get("/api/config").json()
    assert body == {
        "countdown_seconds": 3,
        "countdown_choices": [3, 4, 5, 6, 7, 8, 9, 10],
        "mirror_preview": True,
        "idle_timeout_seconds": 60,
        "default_language": "en",
        "hotspot": False,
        "hotspot_enabled": False,
        "link_seconds": 300,
        "max_shared": 20,
        "power_off": False,
        "reboot": False,
        "network_mode": False,
        "home_wifis": [],
        "filters": [],
        "filter": None,
        "ssh_password": False,
        "camera": True,
    }


def test_countdown_is_chosen_and_kept(client, tmp_path):
    assert client.post("/api/countdown", json={"seconds": 7}).json() == {"countdown_seconds": 7}
    assert client.get("/api/config").json()["countdown_seconds"] == 7
    for bad in (2, 11, "x", None):
        assert client.post("/api/countdown", json={"seconds": bad}).status_code == 422
    assert client.get("/api/config").json()["countdown_seconds"] == 7

    # survives a restart
    cfg = Config(
        photos_dir=tmp_path / "photos",
        frontend_dir=tmp_path / "no-frontend",
        camera=CameraConfig(driver="mock", preview_size=(320, 240), still_size=(640, 480)),
    )
    with TestClient(create_app(cfg)) as again:
        assert again.get("/api/config").json()["countdown_seconds"] == 7


def test_snapshot_is_jpeg(client):
    r = client.get("/api/snapshot")
    assert r.status_code == 200
    assert r.content[:2] == b"\xff\xd8"


def test_capture_and_gallery(client, tmp_path):
    r = client.post("/api/capture")
    assert r.status_code == 200
    photo = r.json()
    assert photo["url"] == f"/photos/{photo['name']}"

    listed = client.get("/api/photos").json()
    assert [p["name"] for p in listed] == [photo["name"]]

    img = client.get(photo["url"])
    assert img.status_code == 200
    assert Image.open(__import__("io").BytesIO(img.content)).size == (640, 480)

    thumb = client.get(photo["thumb_url"])
    assert thumb.status_code == 200
    assert max(Image.open(__import__("io").BytesIO(thumb.content)).size) == 480

    # no temp files left behind
    assert not list((tmp_path / "photos").glob(".capture-*"))
    assert not list((tmp_path / "photos" / ".thumbs").glob(".*.tmp"))


def test_thumb_rejects_bad_names(client):
    assert client.get("/thumbs/..%2F..%2Fetc%2Fpasswd").status_code == 404
    assert client.get("/thumbs/20260101-120000-abcdef.jpg").status_code == 404


@pytest.mark.parametrize("name", ["../etc/passwd", "x.jpg", "20260101-120000-abcdef.png", "..%2Fsecret"])
def test_photo_lookup_rejects_bad_names(client, name):
    assert client.get(f"/photos/{name}").status_code == 404


def test_load_config_from_file(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text('port = 9000\n[camera]\ndriver = "mock"\nrotation = 180\npreview_size = [640, 480]\n[ui]\ncountdown_seconds = 5\n')
    cfg = load_config(f)
    assert cfg.port == 9000
    assert cfg.camera.rotation == 180
    assert cfg.camera.preview_size == (640, 480)
    assert cfg.ui.countdown_seconds == 5


def test_load_config_rejects_unknown_keys(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text("[camera]\nrotaton = 180\n")
    with pytest.raises(ValueError, match="rotaton"):
        load_config(f)


def test_missing_config_file_gives_defaults(tmp_path):
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.host == "127.0.0.1"
    assert cfg.camera.driver == "picamera2"


def test_photo_counters(tmp_path):
    from photobox.photos import PhotoStore

    photos = tmp_path / "photos"
    photos.mkdir()
    store = PhotoStore(photos)
    assert (store.taken_total(), store.count_since(86400)) == (0, 0)
    old = photos / "20260101-120000-aaaaaa.jpg"
    old.write_bytes(b"x")
    os.utime(old, (0, 0))  # long ago
    (photos / "20261130-120000-bbbbbb.jpg").write_bytes(b"x")
    assert store.count_since(86400) == 1
    assert store.taken_total() == 2  # no counter yet: photos on disk
    store.record_taken()  # first photo with a counter: starts from the disk
    assert store.taken_total() == 2
    store.record_taken()
    assert store.taken_total() == 3
    for p in photos.glob("*.jpg"):
        p.unlink()  # photos deleted after a party: the counter stays
    assert (store.count(), store.taken_total()) == (0, 3)


def test_capture_counts_photos(client):
    for _ in range(2):
        assert client.post("/api/capture").status_code == 200
    usage = client.get("/api/status").json()["usage"]
    assert usage == {"photos_24h": 2, "photos_total": 2, "photos_stored": 2}

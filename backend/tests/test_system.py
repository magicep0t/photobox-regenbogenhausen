import importlib.util
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from photobox import system
from photobox.app import create_app
from photobox.config import CameraConfig, Config, HotspotConfig, SystemConfig, load_config

DUMMY_WIFI_KEY = "not-a-real-key"  # hotspot tests only

def test_parse_leases():
    link = {
        "DHCPServer": {
            "PoolOffset": 10,
            "Leases": [
                {"ClientId": [1, 58, 27, 44, 61, 78, 95], "Address": [10, 42, 0, 23], "Hostname": "Pixel-8"},
                {"ClientId": [255, 1, 2], "Address": [10, 42, 0, 24]},
            ],
        }
    }
    assert system.parse_leases(link) == [
        {"ip": "10.42.0.23", "mac": "3a:1b:2c:3d:4e:5f", "name": "Pixel-8"},
        {"ip": "10.42.0.24", "mac": None, "name": None},
    ]
    assert system.parse_leases({}) == []


def test_decode_throttled():
    assert system.decode_throttled("throttled=0x0") == []
    assert system.decode_throttled("throttled=0x80008") == ["temp_limit", "temp_limit_past"]
    assert system.decode_throttled(None) == []


def test_network_mode_file(tmp_path):
    f = tmp_path / "mode"
    assert system.network_mode(f) == "home"  # missing file
    f.write_text("standalone\n")
    assert system.network_mode(f) == "standalone"
    f.write_text("nonsense")
    assert system.network_mode(f) == "home"


def test_fill():
    assert system.fill(("systemctl", "start", "x@{mode}.service"), mode="home") == ["systemctl", "start", "x@home.service"]


@pytest.fixture
def make_client(tmp_path: Path):
    def make(**system_cfg):
        cfg = Config(
            photos_dir=tmp_path / "photos",
            frontend_dir=tmp_path / "no-frontend",
            camera=CameraConfig(driver="mock", preview_size=(320, 240), still_size=(640, 480)),
            system=SystemConfig(network_mode_file=tmp_path / "network-mode", **system_cfg),
        )
        return TestClient(create_app(cfg))

    return make


def test_status_works_without_pi_tools(make_client):
    with make_client() as c:
        body = c.get("/api/status").json()
    assert body["mode"] == "home"
    assert body["admin_wifi"] is None
    assert set(body["ssh"]) == {"active", "password", "sessions"}
    assert body["usage"] == {"photos_24h": 0, "photos_total": 0, "photos_stored": 0}
    assert body["hotspot"] is False
    assert body["system"]["camera"] == "mock"


def test_settings_actions_disabled_by_default(make_client):
    with make_client() as c:
        assert c.post("/api/network-mode", json={"mode": "standalone"}).status_code == 404
        assert c.post("/api/ssh-password", json={"enabled": True}).status_code == 404
        assert c.post("/api/reboot").status_code == 404
        assert c.post("/api/power-off").status_code == 404


def test_network_mode_runs_command(make_client, tmp_path):
    marker = tmp_path / "ran"
    cmd = ("sh", "-c", f"echo {{mode}} > {marker}")
    with make_client(network_mode_command=cmd) as c:
        assert c.post("/api/network-mode", json={"mode": "bogus"}).status_code == 422
        r = c.post("/api/network-mode", json={"mode": "standalone"})
        assert r.status_code == 202
    assert marker.read_text().strip() == "standalone"


def test_ssh_password_runs_command(make_client, tmp_path):
    marker = tmp_path / "ran"
    with make_client(ssh_password_command=("sh", "-c", f"echo {{state}} > {marker}")) as c:
        assert c.post("/api/ssh-password", json={"enabled": False}).status_code == 202
    assert marker.read_text().strip() == "off"


def test_failing_command_is_reported(make_client):
    with make_client(network_mode_command=("false",)) as c:
        assert c.post("/api/network-mode", json={"mode": "home"}).status_code == 500


def test_booth_starts_without_camera(tmp_path):
    # picamera2 isn't installed on a laptop: same as a camera that can't be opened
    cfg = Config(photos_dir=tmp_path / "photos", frontend_dir=tmp_path / "x", camera=CameraConfig(driver="picamera2"))
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/health").json()["camera"] == "unavailable"
        assert c.get("/api/config").json()["camera"] is False
        snap = c.get("/api/snapshot")
        assert snap.status_code == 200 and snap.content[:2] == b"\xff\xd8"
        assert c.post("/api/capture").status_code == 503
        assert c.get("/api/photos").json() == []
    assert not list((tmp_path / "photos").glob(".capture-*"))


def test_photobox_mode_is_a_mode(make_client, tmp_path):
    marker = tmp_path / "ran"
    with make_client(network_mode_command=("sh", "-c", f"echo {{mode}} > {marker}")) as c:
        assert c.post("/api/network-mode", json={"mode": "photobox"}).status_code == 202
    assert marker.read_text().strip() == "photobox"


def test_hotspot_only_in_photobox_mode(tmp_path):
    mode_file = tmp_path / "network-mode"
    cfg = Config(
        photos_dir=tmp_path / "photos",
        frontend_dir=tmp_path / "no-frontend",
        camera=CameraConfig(driver="mock", preview_size=(320, 240), still_size=(640, 480)),
        hotspot=HotspotConfig(enabled=True, password=DUMMY_WIFI_KEY, port=8799),
        system=SystemConfig(network_mode_file=mode_file, network_mode_command=("true",)),
    )
    with TestClient(create_app(cfg)) as c:
        name = c.post("/api/capture").json()["name"]
        for mode, active in (("home", False), ("standalone", False), ("photobox", True)):
            mode_file.write_text(mode + "\n")
            config = c.get("/api/config").json()
            assert (config["hotspot"], config["hotspot_enabled"]) == (active, True)
            assert c.get("/api/status").json()["hotspot"] is active
            assert c.get("/api/hotspot").status_code == (200 if active else 409)
            assert c.post(f"/api/share/{name}").status_code == (200 if active else 409)


def test_hotspot_always_on_without_network_modes(tmp_path):
    cfg = Config(
        photos_dir=tmp_path / "photos",
        frontend_dir=tmp_path / "no-frontend",
        camera=CameraConfig(driver="mock", preview_size=(320, 240), still_size=(640, 480)),
        hotspot=HotspotConfig(enabled=True, password=DUMMY_WIFI_KEY, port=8799),
    )
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/config").json()["hotspot"] is True


# ---------------------------------------------------------------- history (charts)

PROC_STAT = "cpu  {busy} 0 0 {idle} 0 0 0 0 0 0\ncpu0 1 0 0 1 0 0 0 0 0 0\n"
MEMINFO = "MemTotal:        2000000 kB\nMemFree:          100000 kB\nMemAvailable:    1500000 kB\n"


def make_history(tmp_path, **kw):
    from photobox.history import SystemHistory

    (tmp_path / "meminfo").write_text(MEMINFO)
    (tmp_path / "temp").write_text("61234\n")
    (tmp_path / "stat").write_text(PROC_STAT.format(busy=100, idle=900))
    return SystemHistory(tmp_path / "history.csv", proc=tmp_path, thermal=tmp_path / "temp", **kw)


def test_history_cpu_percent_temp_and_memory(tmp_path):
    h = make_history(tmp_path)
    h.sample(now=1000)
    assert h.latest_cpu() is None  # needs two readings
    (tmp_path / "stat").write_text(PROC_STAT.format(busy=400, idle=1000))  # +300 busy, +100 idle
    h.sample(now=1005)
    assert h.latest_cpu() == 75.0
    assert h.series(60, now=1005)["points"] == [[1000.0, None, 61.2, 25.0], [1005.0, 75.0, 61.2, 25.0]]
    assert (tmp_path / "history.csv").read_text() == "1000.0,,61.2,25.0\n1005.0,75.0,61.2,25.0\n"


def test_history_survives_restart_and_drops_old(tmp_path):
    (tmp_path / "history.csv").write_text(
        "100.0,1.0,40.0,10.0\n"  # older than keep
        "garbage\n"
        "5000.0,20.0,50.0,30.0\n"
        "6000.0,,55.0,31.0\n"
    )
    h = make_history(tmp_path, keep=3600)
    h.load(now=6100)
    assert [p[0] for p in h.series(3600, now=6100)["points"]] == [5000.0, 6000.0]
    assert (tmp_path / "history.csv").read_text() == "5000.0,20.0,50.0,30.0\n6000.0,,55.0,31.0\n"
    # an hour past keep: old samples go, the file is rewritten
    h.sample(now=5000 + 3600 + 3600 + 1)
    assert (tmp_path / "history.csv").read_text().splitlines()[0].startswith("12201.0,")


def test_history_clock_going_back(tmp_path):
    h = make_history(tmp_path)
    for t in (1000, 1010, 1020):
        h.sample(now=t)
    h.sample(now=1007)  # clock set back: samples "from the future" go
    assert [p[0] for p in h.series(60, now=1007)["points"]] == [1000.0, 1007.0]
    assert len((tmp_path / "history.csv").read_text().splitlines()) == 2


def test_history_series_averages_down(tmp_path):
    from photobox.history import SystemHistory

    h = SystemHistory(None, interval=5, proc=tmp_path, thermal=tmp_path / "none")
    for i in range(720):  # one hour
        h.t.append(i * 5.0)
        for column, v in zip(h.values, (float(i % 2) * 100, float("nan"), 50.0)):
            column.append(v)
    series = h.series(3600, now=3600, max_points=360)
    assert series["step"] == 10
    assert len(series["points"]) == 360
    assert series["points"][-1][1:] == [50.0, None, 50.0]
    assert len(h.series(60, now=3600)["points"]) == 12  # short range: every sample
    assert h.series(60, now=99999)["points"] == []


def test_history_endpoint(make_client):
    with make_client() as c:
        body = c.get("/api/history?minutes=15").json()
        assert body["fields"] == ["t", "cpu", "temp", "mem"]
        assert c.get("/api/history?minutes=0").status_code == 422
        assert c.get("/api/history?minutes=10080").status_code == 200
        assert "cpu_percent" in c.get("/api/status").json()["system"]


# ---------------------------------------------------------------- several home Wi-Fis


def test_home_wifi_choice(tmp_path):
    mode_file, marker = tmp_path / "network-mode", tmp_path / "ran"
    cfg = Config(
        photos_dir=tmp_path / "photos",
        frontend_dir=tmp_path / "no-frontend",
        camera=CameraConfig(driver="mock", preview_size=(320, 240), still_size=(640, 480)),
        system=SystemConfig(
            network_mode_file=mode_file,
            network_mode_command=("sh", "-c", f"echo {{mode}} > {marker}"),
        ),
        home_wifi={"upstairs": "Up Stairs", "garden": "Garden"},
    )
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/config").json()["home_wifis"] == [
            {"id": "upstairs", "ssid": "Up Stairs"},
            {"id": "garden", "ssid": "Garden"},
        ]
        assert c.post("/api/network-mode", json={"mode": "home:cellar"}).status_code == 422
        assert c.post("/api/network-mode", json={"mode": "home:garden"}).status_code == 202
        assert marker.read_text().strip() == "home:garden"
        for text, mode, wifi in (("home:garden", "home", "garden"), ("home", "home", None), ("photobox", "photobox", None)):
            mode_file.write_text(text + "\n")
            body = c.get("/api/status").json()
            assert (body["mode"], body["home_wifi"]) == (mode, wifi)


def test_home_wifi_config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[home_wifi]\nup-1 = "Up Stairs"\n')
    assert load_config(path).home_wifi == {"up-1": "Up Stairs"}
    path.write_text('[home_wifi]\n"a b" = "x"\n')
    with pytest.raises(ValueError):
        load_config(path)


@pytest.fixture
def home_wifi_script():
    path = Path(__file__).resolve().parents[2] / "deploy/admin/home-wifi.py"
    spec = importlib.util.spec_from_file_location("home_wifi_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_home_wifi_script_edits_config(home_wifi_script):
    edit = home_wifi_script.set_entry
    text = edit('[camera]\nrotation = 180\n', "up", 'Up "S"')
    text = edit(text + '\n[ui]\ncountdown_seconds = 5\n', "garden", "Garden")
    text = edit(text, "up", "Upstairs")
    data = tomllib.loads(text)
    assert data["home_wifi"] == {"up": "Upstairs", "garden": "Garden"}
    assert data["camera"] == {"rotation": 180} and data["ui"] == {"countdown_seconds": 5}
    assert tomllib.loads(edit(text, "up", None))["home_wifi"] == {"garden": "Garden"}


def test_home_wifi_script_wpa_conf(home_wifi_script):
    # test vector from IEEE 802.11 (Annex J.4)
    conf = home_wifi_script.wpa_conf("IEEE", "password", wpa3=False)
    assert "psk=f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e" in conf
    assert "ssid=49454545\n" in conf
    assert "key_mgmt=SAE" in home_wifi_script.wpa_conf("IEEE", "password", wpa3=True)

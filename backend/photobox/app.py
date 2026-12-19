"""FastAPI application: preview stream, capture, gallery and the touch UI."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, system
from .camera import Camera, create_camera
from .camera.unavailable import CameraUnavailable, UnavailableCamera
from .config import Config, load_config
from .filters import Detector, LiveFilter, load_filters, paint_file
from .filters.library import TEMPLATES
from .history import HISTORY_FILE, SystemHistory
from .photos import PhotoStore
from .share import (
    ShareLinks,
    SignedIn,
    album_page,
    expired_page,
    photo_page,
    pick_language,
    portal_page,
    probe_success,
    qr_svg,
    signed_in_page,
    waiting_page,
    wifi_qr_svg,
)

log = logging.getLogger(__name__)

BOUNDARY = "frame"
MAX_SHARED = 20  # photos in one link
NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
FILTER_FILE = "filter.json"  # the chosen filter, next to the photos directory
COUNTDOWN_FILE = "countdown.json"  # countdown chosen on the touchscreen, next to the photos directory
COUNTDOWN_RANGE = range(3, 11)  # seconds the touchscreen offers
DEFAULT_FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


class RevalidatedStaticFiles(StaticFiles):
    """UI files that the browser must re-check on every load (cheap 304 if unchanged).

    Without this the kiosk browser may keep running old JavaScript after a deploy.
    """

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(cfg: Config | None = None, camera: Camera | None = None) -> FastAPI:
    cfg = cfg or load_config()
    try:
        cam = camera or create_camera(cfg.camera)
    except Exception as err:  # no camera must not mean no photobox
        log.exception("Camera not available")
        cam = UnavailableCamera(str(err))
    store = PhotoStore(cfg.photos_dir)
    capture_lock = asyncio.Lock()
    hotspot = cfg.hotspot
    links = ShareLinks(hotspot.link_seconds)
    signed_in = SignedIn()
    background: set[asyncio.Task] = set()
    history = SystemHistory(cfg.photos_dir.parent / HISTORY_FILE)
    frontend = cfg.frontend_dir or DEFAULT_FRONTEND_DIR

    # costumes: painted into photos here, drawn over the live view by the touch UI
    detector = Detector()
    filters = load_filters(frontend / "filters") if cfg.ui.filters and detector.available else {}
    if cfg.ui.filters and not filters:
        log.warning("No filters: pictures, models or onnxruntime are missing")
    live = LiveFilter(cam.preview, detector)
    filter_file = cfg.photos_dir.parent / FILTER_FILE
    active_filter: str | None = None
    try:
        saved = json.loads(filter_file.read_text())["id"]
        active_filter = saved if saved in filters else None
    except (OSError, ValueError, KeyError, TypeError):
        pass
    countdown_file = cfg.photos_dir.parent / COUNTDOWN_FILE
    countdown = cfg.ui.countdown_seconds
    try:
        saved = json.loads(countdown_file.read_text())["seconds"]
        if saved in COUNTDOWN_RANGE and not isinstance(saved, bool):
            countdown = saved
    except (OSError, ValueError, KeyError, TypeError):
        pass

    def save_json(path: Path, data: dict) -> None:
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(json.dumps(data) + "\n")
        os.replace(tmp, path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal cam
        cfg.photos_dir.mkdir(parents=True, exist_ok=True)
        try:
            await asyncio.to_thread(cam.start)
        except Exception as err:
            log.exception("Camera failed to start")
            cam = UnavailableCamera(str(err))
            await asyncio.to_thread(cam.start)
        log.info("Camera started: %s", cam.name)
        if filters:
            live.use(cam.preview)
            live.choose(filters.get(active_filter))
            live.start()

        async def record():  # CPU, temperature, memory for the charts
            try:
                await asyncio.to_thread(history.load)  # a week of samples: takes a few seconds
            except Exception:
                log.exception("Could not load the system history")
            while True:
                try:
                    await asyncio.to_thread(history.sample)
                except Exception:
                    log.exception("System sample failed")
                await asyncio.sleep(history.interval)

        recorder = asyncio.create_task(record())
        try:
            yield
        finally:
            recorder.cancel()
            await asyncio.to_thread(live.stop)
            await asyncio.to_thread(cam.stop)

    app = FastAPI(title="Photobox", version=__version__, lifespan=lifespan)
    app.state.share_links = links

    if hotspot.enabled:
        # Phones in the hotspot network reach the backend on hotspot.address:port.
        # There they only get the captive portal and single shared photos.
        # How the portal works: see photobox/share.py.
        phone_server = (hotspot.address, hotspot.port)
        portal_url = f"http://{hotspot.address}{'' if hotspot.port == 80 else f':{hotspot.port}'}/"

        @app.middleware("http")
        async def hotspot_guard(request: Request, call_next):
            server = request.scope.get("server")
            if not server or tuple(server) != phone_server:
                return await call_next(request)  # touchscreen side: everything allowed

            path = request.url.path
            host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
            client = request.client.host if request.client else ""
            lang = pick_language(request.headers.get("accept-language"))

            probe = probe_success(path)
            if probe and client in signed_in:
                status, ctype, body = probe
                return Response(body, status_code=status, media_type=ctype, headers=NO_STORE)
            if probe or host != hotspot.address:
                # connectivity check or any other website: send the phone to the portal
                return RedirectResponse(portal_url, status_code=302, headers=NO_STORE)

            if path == "/":
                shared = [(token, f"photobox-{name}") for token, name in links.active() if store.get(name)]
                page = portal_page(lang, shared) if shared else waiting_page(lang)
                return HTMLResponse(page, headers=NO_STORE)
            if path == "/signin" and request.method == "POST":
                signed_in.add(client)
                log.info("Phone %s signed in to the hotspot portal", client)
                return HTMLResponse(signed_in_page(lang, hotspot.ssid), headers=NO_STORE)
            if path.startswith("/d/"):
                return await call_next(request)
            return Response("Not found", status_code=404)

    # written by deploy/deploy.sh; read per request, frontend-only deploys don't restart the backend
    build_file = Path(__file__).resolve().parents[2] / "BUILD"

    @app.get("/api/health")
    async def health():
        build = build_file.read_text().strip() if build_file.is_file() else "dev"
        return {"status": "ok", "version": __version__, "build": build, "camera": cam.name}

    @app.get("/api/config")
    async def ui_config():
        return {
            "countdown_seconds": countdown,
            "countdown_choices": list(COUNTDOWN_RANGE),
            "mirror_preview": cfg.ui.mirror_preview,
            "idle_timeout_seconds": cfg.ui.idle_timeout_seconds,
            "default_language": cfg.ui.default_language,
            "hotspot": hotspot_active(),  # "To phone" buttons (the status updates it)
            "hotspot_enabled": hotspot.enabled,  # the feature exists (help texts)
            "link_seconds": hotspot.link_seconds,
            "max_shared": MAX_SHARED,
            "power_off": bool(cfg.system.power_off_command),
            "reboot": bool(cfg.system.reboot_command),
            "network_mode": bool(cfg.system.network_mode_command),
            "home_wifis": [{"id": i, "ssid": ssid} for i, ssid in cfg.home_wifi.items()],
            "ssh_password": bool(cfg.system.ssh_password_command),
            "camera": not isinstance(cam, UnavailableCamera),
            "filters": [
                {
                    "id": f.id,
                    "name": f.name,
                    "sprites": [s.file for s in f.sprites],
                    "widths": [TEMPLATES[s.anchor][0] for s in f.sprites],
                    "heads": [s.anchor == "head" for s in f.sprites],
                }
                for f in filters.values()
            ],
            "filter": active_filter,
        }

    # ------------------------------------------------------------ filters

    @app.post("/api/filter")
    async def choose_filter(id: str | None = Body(None, embed=True)):  # Debian's FastAPI rejects null for "..."
        """Choose a filter (null = none) for the live view and all following photos."""
        nonlocal active_filter
        if id is not None and id not in filters:
            raise HTTPException(404, "No such filter")
        active_filter = id
        live.choose(filters.get(id))
        try:
            save_json(filter_file, {"id": id})
        except OSError:
            log.exception("Could not save the chosen filter")
        return {"filter": id}

    # ------------------------------------------------------------ countdown

    @app.post("/api/countdown")
    async def choose_countdown(seconds: int = Body(..., embed=True)):
        """Countdown length before a photo, chosen on the touchscreen (kept across restarts)."""
        nonlocal countdown
        if seconds not in COUNTDOWN_RANGE:
            raise HTTPException(422, f"Countdown must be {COUNTDOWN_RANGE.start}–{COUNTDOWN_RANGE.stop - 1} seconds")
        countdown = seconds
        try:
            save_json(countdown_file, {"seconds": seconds})
        except OSError:
            log.exception("Could not save the countdown")
        return {"countdown_seconds": seconds}

    @app.get("/api/filter/live")
    async def live_filter(request: Request):
        """Where the costumes are right now, as server-sent events (see filters/live.py)."""

        async def events():
            live.watch(True)
            try:
                seq = 0
                while not await request.is_disconnected():
                    seq, message = await asyncio.to_thread(live.updates.wait_for_frame, seq)
                    yield b": still here\n\n" if message is None else b"data: " + message + b"\n\n"
            finally:
                live.watch(False)

        return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    async def apply_filter(photo: Path, name: str) -> None:
        """Paint the chosen filter into ``photo`` (a temp file); the original goes to .originals/``name``."""
        filt = filters.get(active_filter)
        if filt is None:
            return
        painted = photo.with_suffix(".filter")
        try:
            people = await asyncio.to_thread(paint_file, photo, painted, filt, detector, cfg.camera.jpeg_quality)
            if people:
                store.originals_dir.mkdir(mode=0o750, exist_ok=True)
                os.chmod(painted, 0o640)
                os.link(photo, store.originals_dir / name)
                os.replace(painted, photo)
        except Exception:  # better a photo without a costume than no photo
            log.exception("Filter %s failed", filt.id)
        finally:
            painted.unlink(missing_ok=True)

    @app.get("/api/stream")
    async def stream(request: Request):
        async def frames():
            seq = count = 0
            while not await request.is_disconnected():
                seq, frame = await asyncio.to_thread(cam.preview.wait_for_frame, seq)
                if frame is None:
                    continue  # timeout (e.g. preview paused during a capture); keep waiting
                count += 1
                if active_filter and (count % 6 if live.paused else count % 3 == 0):
                    continue  # showing the pictures takes half the CPU, the filter needs some of it
                yield (
                    f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(frame)}\r\n\r\n".encode()
                    + frame
                    + b"\r\n"
                )

        return StreamingResponse(
            frames(),
            media_type=f"multipart/x-mixed-replace; boundary={BOUNDARY}",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/snapshot")
    async def snapshot():
        """Latest preview frame as a single JPEG (handy for checks and thumbnails)."""
        _, frame = await asyncio.to_thread(cam.preview.wait_for_frame, -1, 3.0)
        if frame is None:
            raise HTTPException(503, "No preview frame available")
        return StreamingResponse(iter([frame]), media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/capture")
    async def capture():
        if capture_lock.locked():
            raise HTTPException(409, "A capture is already in progress")
        async with capture_lock:
            path = store.new_path()
            # write to a temp file first so the gallery never sees half-written photos
            fd, tmp = tempfile.mkstemp(dir=cfg.photos_dir, prefix=".capture-", suffix=".jpg")
            os.close(fd)
            live.pause(True)
            try:
                await asyncio.to_thread(cam.capture, Path(tmp))
                os.chmod(tmp, 0o640)
                await apply_filter(Path(tmp), path.name)
                os.replace(tmp, path)
                try:
                    store.record_taken()
                except OSError:
                    log.exception("Could not update the photo counter")
            except CameraUnavailable:
                Path(tmp).unlink(missing_ok=True)
                raise HTTPException(503, "Camera not available") from None
            except Exception:
                log.exception("Capture failed")
                Path(tmp).unlink(missing_ok=True)
                raise HTTPException(500, "Capture failed") from None
            finally:
                live.pause(False)
        photo = store.photo(path)
        log.info("Captured %s", photo.name)
        await asyncio.to_thread(store.thumb, photo.name)
        return photo.to_dict()

    @app.get("/api/photos")
    async def list_photos(limit: int = Query(50, ge=1, le=500)):
        return [p.to_dict() for p in store.list(limit=limit)]

    @app.post("/api/photos/trash")
    async def trash_photos(names: list[str] = Body(..., embed=True)):
        """Remove photos from the gallery; the files are kept in the trash folder (see PhotoStore.trash)."""
        moved = await asyncio.to_thread(store.trash, names)
        log.info("%d photos moved to the trash", moved)
        return {"trashed": moved}

    @app.get("/photos/{name}")
    async def get_photo(name: str):
        path = store.get(name)
        if path is None:
            raise HTTPException(404, "Photo not found")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/thumbs/{name}")
    async def get_thumb(name: str):
        path = await asyncio.to_thread(store.thumb, name)
        if path is None:
            raise HTTPException(404, "Photo not found")
        return FileResponse(path, media_type="image/jpeg")

    # ------------------------------------------------------------ phone sharing

    def hotspot_active() -> bool:
        """Guest Wi-Fi on right now? It runs only in photobox mode (built-in Wi-Fi)."""
        if not hotspot.enabled:
            return False
        if not cfg.system.network_mode_command:
            return True  # no network modes (e.g. on a laptop): always on
        return system.network_mode(cfg.system.network_mode_file) == "photobox"

    def require_hotspot():
        if not hotspot.enabled:
            raise HTTPException(404, "Hotspot is not enabled")
        if not hotspot_active():
            raise HTTPException(409, "The guest Wi-Fi is only on in photobox mode")

    @app.get("/api/hotspot")
    async def hotspot_info():
        require_hotspot()
        return {"ssid": hotspot.ssid, "qr_svg": wifi_qr_svg(hotspot.ssid, hotspot.password)}

    @app.post("/api/share/{name}")
    async def share_photo(name: str):
        """New short-lived link to one photo, as URL and QR code."""
        require_hotspot()
        if store.get(name) is None:
            raise HTTPException(404, "Photo not found")
        return share_link(links.create(name))

    @app.post("/api/share")
    async def share_photos(names: list[str] = Body(..., embed=True)):
        """One short-lived link to several photos (selected in the gallery)."""
        require_hotspot()
        names = list(dict.fromkeys(names))
        if not 1 <= len(names) <= MAX_SHARED:
            raise HTTPException(422, f"Share 1 to {MAX_SHARED} photos")
        if any(store.get(name) is None for name in names):
            raise HTTPException(404, "Photo not found")
        return share_link(links.create(names[0]) if len(names) == 1 else links.create_album(names))

    def share_link(token: str) -> dict:
        port = "" if hotspot.port == 80 else f":{hotspot.port}"
        url = f"http://{hotspot.address}{port}/d/{token}"
        return {"url": url, "expires_in": hotspot.link_seconds, "qr_svg": qr_svg(url)}

    @app.get("/d/{token}")
    async def phone_page(token: str, request: Request):
        lang = pick_language(request.headers.get("accept-language"))
        album = [(t, f"photobox-{name}") for t, name in links.resolve_album(token) or [] if store.get(name)]
        if album:
            return HTMLResponse(album_page(lang, album), headers=NO_STORE)
        name = links.resolve(token)
        if name is None or store.get(name) is None:
            return HTMLResponse(expired_page(lang), status_code=410, headers=NO_STORE)
        return HTMLResponse(photo_page(lang, token, f"photobox-{name}"), headers=NO_STORE)

    @app.get("/d/{token}/photo.jpg")
    async def phone_photo(token: str, download: bool = False):
        name = links.resolve(token)
        path = store.get(name) if name else None
        if path is None:
            raise HTTPException(410, "Link expired")
        return FileResponse(
            path,
            media_type="image/jpeg",
            filename=f"photobox-{name}",
            content_disposition_type="attachment" if download else "inline",
            headers=NO_STORE,
        )

    # ------------------------------------------------------------ settings screen

    @app.get("/api/status")
    async def status():
        """Everything the settings screen shows: network, usage, SSH, system."""

        def collect():
            data = system.collect_network(cfg.system.network_mode_file)
            data["ssh"] = system.collect_ssh()
            data["system"] = system.collect_system(cfg.photos_dir)
            data["usage"] = {
                "photos_24h": store.count_since(24 * 3600),
                "photos_total": store.taken_total(),
                "photos_stored": store.count(),
            }
            data["hotspot"] = hotspot_active()
            data["system"]["cpu_percent"] = history.latest_cpu()
            data["system"]["camera"] = cam.name
            data["system"]["build"] = build_file.read_text().strip() if build_file.is_file() else "dev"
            admin = cfg.admin_wifi
            data["admin_wifi"] = (
                {
                    "ssid": admin.ssid,
                    "address": admin.address,
                    "qr_svg": wifi_qr_svg(admin.ssid, admin.password),
                }
                if admin.enabled and data["mode"] == "standalone"
                else None
            )
            return data

        return await asyncio.to_thread(collect)

    @app.get("/api/history")
    async def system_history(minutes: int = Query(60, ge=1, le=7 * 24 * 60)):
        """CPU load (%), temperature (°C) and memory (%) over the last minutes, for the charts."""
        return await asyncio.to_thread(history.series, minutes * 60)

    def command_or_404(command: tuple[str, ...], what: str) -> tuple[str, ...]:
        if not command:
            raise HTTPException(404, f"{what} is not enabled")
        return command

    async def execute(command: list[str]) -> None:
        if not await asyncio.to_thread(system.execute, command):
            raise HTTPException(500, "Command failed")

    def later(command: list[str]) -> None:
        """Run after a second, so the UI can show its goodbye message first."""

        async def run():
            await asyncio.sleep(1)
            await asyncio.to_thread(system.execute, command)

        task = asyncio.create_task(run())
        background.add(task)
        task.add_done_callback(background.discard)

    @app.post("/api/network-mode", status_code=202)
    async def set_network_mode(mode: str = Body(..., embed=True)):
        command = command_or_404(cfg.system.network_mode_command, "Network mode switching")
        modes = [*system.MODES, *(f"home:{wifi_id}" for wifi_id in cfg.home_wifi)]
        if mode not in modes:
            raise HTTPException(422, f"mode must be one of {modes}")
        await execute(system.fill(command, mode=mode))
        return {"mode": mode}

    @app.post("/api/ssh-password", status_code=202)
    async def set_ssh_password(enabled: bool = Body(..., embed=True)):
        command = command_or_404(cfg.system.ssh_password_command, "SSH settings")
        await execute(system.fill(command, state="on" if enabled else "off"))
        return {"password": enabled}

    @app.post("/api/reboot", status_code=202)
    async def reboot():
        later(list(command_or_404(cfg.system.reboot_command, "Reboot")))
        return {"status": "rebooting"}

    @app.post("/api/power-off", status_code=202)
    async def power_off():
        later(list(command_or_404(cfg.system.power_off_command, "Power off")))
        return {"status": "powering off"}

    frontend_dir = cfg.frontend_dir or DEFAULT_FRONTEND_DIR
    if (frontend_dir / "index.html").exists():
        app.mount("/", RevalidatedStaticFiles(directory=frontend_dir, html=True), name="frontend")
    else:
        log.warning("No frontend found at %s; serving API only", frontend_dir)

    return app

# CLAUDE.md – Photobox Regenbogenhausen

DIY touchscreen photo booth on a Raspberry Pi 4 for parties. Public repo
(MIT): `github.com/magicep0t/photobox-regenbogenhausen`. Private details (IPs,
accounts, current state) are in `CLAUDE.local.md`, the German operating manual
for the owner is `HowToPhotobox.md`; both are git-excluded via
`.git/info/exclude` and must never be committed.

## Contents

1. [Rules](#1-rules)
2. [Architecture](#2-architecture)
3. [Files](#3-files)
4. [API](#4-api)
5. [Pi paths](#5-pi-paths)
6. [Development](#6-development)

## 1. Rules

- **Every 10 user messages in a session, update this file, `CLAUDE.local.md`
  and `HowToPhotobox.md` without being asked** (whatever changed: features,
  files, state, open items). Also update them at the end of any larger change.
- Talk to the user in **English**, unless `CLAUDE.local.md` names another
  language (personal preference, e.g. German); that file wins. Code, comments,
  README, commits are always in **English**.
  UI is English with an EN/DE toggle (`frontend/i18n.js`, keep both languages
  in sync; phone pages in `share.py` too).
- Plan first for bigger changes; the user approves phases.
- Python only on the backend, **no PHP**. Frontend: plain HTML/CSS/JS, no build step.
- **Never commit** photos, real IPs of the home network, passwords, keys,
  `deploy/.env`, `config.local.toml`, `HowToPhotobox.md`, `CLAUDE.local.md`.
  Before committing, scan the staged diff with the grep from `CLAUDE.local.md`.
  (`10.42.0.1` and `192.168.73.x` are fixed design addresses and fine.)
- Commits: `git -c user.name=benton -c user.email=13524431+magicep0t@users.noreply.github.com commit …`,
  ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Push to `main` after committing.
- Never show Wi-Fi passwords in chat (they live in `/etc/photobox/config.toml` on the Pi).
- **Temporary files** (test scripts, screenshots, browser profiles, scratch data): if a
  global/user-level CLAUDE.md defines a place for them, use that. Otherwise use only the
  project's own `temp/` folder (git-ignored), grouped by purpose (e.g. `temp/ui-test/`,
  `temp/screenshots/`). Never write elsewhere on the user's system (no `~/…`, no `/tmp`
  leftovers), so the project stays self-contained.
- Laptop shell is zsh: wrap ssh with options in `bash -c '…'`. Don't `pkill -f` a
  pattern that also matches your own command line.

## 2. Architecture

```
Pi 4 (Debian 13 trixie, Raspberry Pi OS Lite 64-bit)
├─ photobox.service        python3 -m photobox (FastAPI/uvicorn, user photobox, hardened)
│    ├─ 127.0.0.1:8000     touch UI + API (never exposed)
│    └─ 10.42.0.1:80       guest phones only: captive portal + photo links
├─ photobox-kiosk.service  cage + Chromium --kiosk → 127.0.0.1:8000/?kiosk=1 on tty1
├─ photobox-netmode        built-in wlan0 (one radio, no USB stick), one job at a time:
│    home[:ID]   wpa_supplicant@wlan0, DHCP client (maintenance at home); ID picks one of
│                several home Wi-Fis ([home_wifi] in config.toml)
│    standalone  photobox-admin-wifi: hostapd AP "Photobox-Admin", 2.4 GHz ch 6,
│                192.168.73.1/24, networkd DHCP .100–.149, no router/DNS (maintenance away)
│    photobox    photobox-hotspot(-dns): guest AP "Photobox", 5 GHz ch 36, 10.42.0.1/24,
│                dnsmasq DNS-only (every name → 10.42.0.1), nft table only while it runs.
│                No Wi-Fi maintenance in this mode (cable or touchscreen)
└─ polkit 50-photobox.rules  user photobox may only: power off, reboot, start
                             photobox-netmode@{home,home:ID,standalone,photobox} and photobox-ssh-password@{on,off}
```

Hardware: Pi 4 2 GB, HDMI touchscreen 1920×1200 with USB touch "CXDIS"
(0416:c168; reports every tap also as mouse), Raspberry Pi Camera Module 3
(IMX708, autofocus; OV5647 and Camera Module v2 IMX219 also work). Built-in Wi-Fi
BCM43455: max. one AP, AP+STA only on one channel → modes instead of a USB stick (removed 2026-11).
Later: gphoto2 camera, printer (CUPS), GPIO buzzer, branding.

Screen layout: stage (preview/layers) left, menu column 260 px right.
UI states (`frontend/app.js`):
`live → countdown → result → live`, `live → timer` (countdown length 3–10 s, menu buttons), `live ↔ filters` (strip at the bottom, the middle one is chosen), `live → gallery → viewer`, `gallery → select → share | confirm` (several photos: one link, or delete),
`result|viewer|select → share` (QR ① Wi-Fi, ② photo link), `live → wifi`,
`live → settings → netmode (→ homewifi, if `[home_wifi]` has entries) | confirm | help | history | power1 → power2 → powering | rebooting`
(history = tap the System card: SVG charts of CPU %, temperature, memory %; ranges 15 min–7 days, tap = value at that time).
"To phone"/"Phone Wi-Fi" buttons whenever `[hotspot]` is enabled; outside photobox mode they ask,
switch to it (`withHotspot()`), wait until the AP is up and then go on.
Tap on the live preview takes a photo, another tap during the countdown cancels it (`cancelCountdown()`). Idle timeout 60 s back to live (share
closes, link stays valid; settings/confirm/help/history ×5). Help (settings → Help) renders
`HELP` from `i18n.js` (sections with `when` = `/api/config` flag, `**bold**`, `{placeholders}`). A capture-phase click guard drops
clicks within 400 ms after a click or state change (double taps).

## 3. Files

```
backend/photobox/
  __main__.py      binds sockets (hotspot socket with IP_FREEBIND), runs uvicorn
  app.py           create_app(): all routes, hotspot_guard middleware, camera fallback
  config.py        frozen dataclasses from TOML ($PHOTOBOX_CONFIG or /etc/photobox/config.toml);
                   unknown keys = error. Sections: camera, ui, hotspot, admin_wifi, home_wifi (ID = "SSID"), system
  camera/base.py   Camera ABC + FrameBuffer (latest MJPEG frame, wait_for_frame)
  camera/picamera.py  picamera2: preview YUV420 → MJPEGEncoder, auto size (1536 px wide,
                   sensor aspect), FrameRate=preview_fps, AF continuous; capture: keep
                   LensPosition, switch to still config, then back
  camera/mock.py   Pillow test images (dev/tests)
  camera/unavailable.py  UnavailableCamera: notice frame "Kamera nicht gefunden", capture → 503
  filters/         costumes on people, offline: detect.py (YuNet faces + MoveNet bodies via onnxruntime →
                   Person), library.py (loads frontend/filters/*/filter.json), place.py (affine matrix per
                   picture, same for live view and photo; FACE_WINDOW = nobody's face is
                   covered by others, duplicated in app.js), paint.py (into the full-resolution photo, Pillow),
                   live.py (LiveFilter: face thread + body thread, only while a filter is on and watched;
                   Tracker ids); models/ (MoveNet, 19 MB, not in git → deploy/get-models.sh)
  history.py       SystemHistory: background task samples /proc/stat (CPU % from deltas), thermal zone,
                   /proc/meminfo every 5 s; appends to ../system-history.csv (t,cpu,temp,mem), keeps 7 days
                   (older dropped, file rewritten ~hourly; clock going back drops the "future");
                   compact arrays in memory; series() averages into ≤ 360 time slots
  photos.py        PhotoStore: names YYYYMMDD-HHMMSS-xxxxxx.jpg, thumbs in .thumbs/ (480 px), photos without
                   their filter in .originals/ (same name, not in the gallery), trash() moves photos to
                   Papierkorb/ (inside the photos dir), count(),
                   count_since(), taken_total()/record_taken() (counter ../photo-stats.json, survives
                   deleting photos)
  share.py         ShareLinks (random tokens, TTL, active(), albums), SignedIn (portal "Done" per IP),
                   QR SVGs (segno), connectivity-probe answers, phone HTML pages (EN/DE)
  system.py        status collectors (ip -j, networkctl --json, ss, /sys, vcgencmd,
                   timedatectl), parsers, execute() for [system] commands; MODES; wlan0 "role"
                   home|admin|guest
backend/tests/     test_app.py, test_filters.py, test_share.py, test_system.py (pytest, mock camera)
frontend/          index.html (SVG icon symbols, layers), app.js (states/menus), app.css, i18n.js (TEXTS + HELP)
  filters/<id>/    one filter: filter.json, icon.png, costume parts; **README-Filter.md there = guide for drawing
                   or replacing costumes**. The UI draws them on <canvas id="costumes"> over the preview
art/               draw.py draws the costumes (SVG → PNG with Chromium, overwrites frontend/filters/<id>),
                   svg/ sources, templates/ for other artists
deploy/
  deploy.sh        laptop → Pi: tests, rsync backend/frontend/deploy to /opt/photobox (root-owned),
                   reinstall changed units/polkit/udev, re-apply the network mode if hotspot/admin
                   changed, restart what changed, health check.
                   Options: --dry-run --no-tests --host=ADDR. Reads deploy/.env (PHOTOBOX_HOST,
                   PHOTOBOX_SSH_USER, PHOTOBOX_SSH_OPTS)
  get-models.sh    downloads the body model for the filters (checksum), called by deploy.sh
  setup-pi.sh      idempotent base setup as root: apt packages, user photobox (video,input,render),
                   dirs, onnxruntime wheel → /opt/photobox/vendor (Debian's package crashes on the
                   Pi 4: illegal instruction), polkit, config_default() adds missing config keys (never overwrites),
                   random hotspot/admin passwords, removes old USB-stick files, udev, enable units,
                   disables wpa_supplicant@wlan0 autostart. Re-run after deploys adding system parts
  systemd/         photobox, photobox-kiosk, photobox-hotspot, photobox-hotspot-dns, photobox-netmode,
                   photobox-netmode@, photobox-admin-wifi, photobox-ssh-password@
  hotspot/         hostapd-conf.py guest|admin (writes /run/…/hostapd.conf from config.toml, both wlan0),
                   10-photobox-wlan0-guest.network (10.42.0.1/24, DHCP, emits router+DNS),
                   hotspot.nft (wlan0 guests: only DHCP, DNS, :80, ping; no forwarding)
  admin/           home-wifi.py list|add|import|remove (run on the Pi as root; SSIDs go to [home_wifi],
                   passwords to /etc/wpa_supplicant/photobox-home-ID.conf, root only; restart the
                   backend and kiosk once afterwards; `--wpa3` only for WPA3-only networks),
                   netmode.sh apply|set home[:ID]|standalone|photobox (plain home = last home Wi-Fi;
                   wpa_supplicant-wlan0.conf is a symlink to the chosen one; mode file /etc/photobox/network-mode;
                   copies 10-photobox-wlan0-ap/-guest.network to /run/systemd/network/, beats
                   20-wlan0.network), ssh-password.sh on|off
                   (/etc/ssh/sshd_config.d/05-photobox-password.conf, sshd -t, reload)
  polkit/50-photobox.rules   udev/70-photobox-touch.rules (LIBINPUT_IGNORE_DEVICE on the mouse half)
  kiosk/cursors/default/ invisible Xcursor theme named "default" (cage ignores XCURSOR_THEME); kiosk unit sets XCURSOR_PATH
config.example.toml  all keys with defaults/comments
docs/PLAN.md       phases 0–11 (all done) and later ideas
```

## 4. API

Touch side (127.0.0.1:8000): `GET /api/health` (build, camera), `GET /api/config`
(UI flags: hotspot = phone sharing on now, hotspot_enabled, link_seconds, power_off, reboot, network_mode, home_wifis [{id, ssid}], ssh_password, camera, filters [{id, name, sprites, widths, heads}], filter = chosen id or null),
`GET /api/stream` (MJPEG), `GET /api/snapshot`, `POST /api/capture` (503 = no camera),
`POST /api/filter {"id"|null}` (kept in ../filter.json), `POST /api/countdown {"seconds"}` (3–10, else 422; kept in
../countdown.json, wins over `[ui] countdown_seconds`; `/api/config` has countdown_seconds + countdown_choices), `GET /api/filter/live` (server-sent events: where each
costume part goes, matrices for a picture of width 1), `GET /api/photos?limit`, `POST /api/photos/trash {"names"}`, `GET /photos/{name}`, `GET /thumbs/{name}`,
`GET /api/hotspot`, `POST /api/share/{name}` and `POST /api/share {"names"}` (≤ 20, one album link; used by the UI)
(link + QR, `link_seconds`=300; all 409
outside photobox mode, always on if no `network_mode_command`),
`GET /api/status` (`mode`, `home_wifi` = chosen ID or null, + `usage` {photos_24h, photos_total, photos_stored}, `hotspot`, `system.cpu_percent`),
`GET /api/history?minutes=1..10080` ({seconds, now, step, fields [t,cpu,temp,mem], points}), `POST /api/network-mode {"mode"}` (home, home:ID, standalone, photobox), `POST /api/ssh-password {"enabled"}`,
`POST /api/reboot`, `POST /api/power-off`. Actions return 404 if their
`[system] *_command` is empty; `{mode}`/`{state}` are filled in.

Phone side (10.42.0.1:80): connectivity probes → 302 to portal until "Done"
(`POST /signin`), then success answers; `/` lists all active shared photos
(newest first) or a waiting page; `/d/{token}` (one photo or an album with "Save all"), `/d/{token}/photo.jpg[?download=1]`;
anything else 404. Static UI files are served with `Cache-Control: no-cache`.

Filters on the Pi 4 (2 GB, kiosk running): faces ~0.1 s, bodies ~0.4 s, live view 5–7 updates/s, a photo
takes about 3 s longer for one person and 7–9 s for 12; backend ~165 MB, < 50 °C with the fan. While a filter is on,
`/api/stream` drops every third picture to free CPU. If a filter fails, the plain photo is kept.

## 5. Pi paths

Code `/opt/photobox` (+ `BUILD` = deployed git describe), photos
`/var/lib/photobox/photos` (never leave the Pi), config
`/etc/photobox/config.toml` (640 root:photobox), mode
`/etc/photobox/network-mode`. Home Wi-Fi is NOT netplan:
`/etc/wpa_supplicant/wpa_supplicant-wlan0.conf` (symlink, see `home-wifi.py`) + `/etc/systemd/network/20-wlan0.network`.
Cable end0 via netplan (DHCP). Kiosk screenshot:
`sudo -u photobox env XDG_RUNTIME_DIR=/run/user/997 WAYLAND_DISPLAY=wayland-0 grim /tmp/s.png`.
`iw` is in `/usr/sbin`. The camera is not hot-pluggable (reboot after reconnecting).

## 6. Development

```bash
cd backend && python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest -q                                   # 91 tests
PHOTOBOX_CONFIG=../config.local.toml .venv/bin/python -m photobox   # mock camera, :8765, portal :8766
```

`config.local.toml` (git-ignored) uses the mock camera and harmless commands
(`["true"]`, mode written to a scratch file). UI flows can be driven headless:
laptop snap Chromium with `--remote-debugging-port` + a small CDP script
(Python `websocket`, in `backend/.venv`); scripts, screenshots and the Chromium profile go in
the temp folder from the rules (snap Chromium can't write to `/tmp` or hidden folders). Against the real Pi: `ssh -L 8011:127.0.0.1:8000 …`.

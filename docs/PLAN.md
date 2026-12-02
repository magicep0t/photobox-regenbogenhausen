# Plan

## Decisions

- **Architecture:** Python/FastAPI backend + HTML/CSS/JS frontend shown in a
  Chromium kiosk under `cage`.
- **Camera abstraction:** one interface, drivers per camera. `picamera2` for the
  prototype, `gphoto2` for a real camera later.
- **Language:** code, docs and commits in English. UI in English with a toggle
  to German; the choice persists until toggled again.
- **Privacy:** photos only on the Pi, backend bound to `127.0.0.1`, no network
  gallery in the prototype. No photos, IPs, passwords or keys in the repo.
- **License:** MIT.

## Touch flow (prototype)

1. **Start screen** — live preview, tap anywhere to take a photo
2. **Countdown** — 3 – 2 – 1, white flash
3. **Result** — "Again" / "Done" (print comes later)
4. **Gallery** — recent photos; back to start after a timeout

## Phases

| # | What | Done when |
|---|---|---|
| 0 ✅ | Repository, README, license, skeleton | repo on GitHub |
| 1 ✅ | Pi base (`deploy/setup-pi.sh`): `python3-picamera2`, `cage`, `chromium` (no recommends); system user `photobox` (`video`, `input`); `/opt/photobox`, `/var/lib/photobox` | camera works as user `photobox` |
| 2 ✅ | Backend: camera layer, `GET /stream`, `POST /capture`, `GET /photos`, config file (rotation, resolution, countdown) | preview + capture in a laptop browser via SSH tunnel |
| 3 ✅ | Frontend (menu on the right): start → countdown → flash → result → gallery, idle timeout, EN/DE toggle | full flow in a laptop browser via SSH tunnel |
| 4 ✅ | Kiosk: `photobox.service` + `photobox-kiosk.service`, autostart, no screen blanking, touch check | Pi reboots straight into the booth |
| 5 ✅ | `deploy/deploy.sh`: rsync laptop → Pi, restart service | one command to deploy |
| 6 ✅ | Photos to phones: 5 GHz guest hotspot on a USB Wi-Fi stick (hostapd, firewalled), QR codes for Wi-Fi + a 5-minute photo link (several at once); power-off button with two confirmations; no "take photo" button (tap the preview) | guest downloads a photo with a phone |
| 7 ✅ | Settings screen (gear button): status over the preview (network, devices, SSH, temperature, …); switch home Wi-Fi ↔ standalone (own admin Wi-Fi + DHCP, `192.168.73.0/24`); SSH password login on/off; restart; power off. Booth starts without network and without camera; Camera Module 3 with autofocus | box runs at a party away from home |
| 8 ✅ | No USB Wi-Fi stick: the built-in Wi-Fi has three modes, switched on the settings screen: home (maintenance via home Wi-Fi), standalone (maintenance via own admin Wi-Fi) and photobox (guest hotspot for phones; maintenance only by cable). Help screen, usage statistics (photos in 24 h / in total) | one Wi-Fi chip does everything |
| 9 ✅ | System history: tap the System card for charts of CPU load (now in %), temperature and memory over 15 min – 7 days (stored on disk, older than a week dropped); connected-devices list removed | see the Pi's health over a party |
| 10 ✅ | Several home Wi-Fis: *Home* on the Wi-Fi mode screen opens a list to choose from; networks are added on the Pi with `deploy/admin/home-wifi.py` (passwords readable by root only) | switch between two home Wi-Fis on the touchscreen |
| 11 ✅ | Photo filters: *Filter* opens a strip over the live view; costumes (chubby Santas, Knecht Ruprecht, Krampus, angels) on faces or whole bodies, live and in the photo, computed offline on the Pi | live view follows people, photo dressed up in a few seconds |

## Later

- File manager for the owner's phone: manage the trash folder (`Papierkorb`, restore or delete for good)
  and tidy up photos while guests use the booth. Needs a login and must stay out of reach for guests
- Printer (CUPS)
- Real camera via gphoto2
- Physical buzzer button (GPIO)
- Frames / party branding
- Captive-portal tricks if phones refuse to use a Wi-Fi without internet

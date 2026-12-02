#!/usr/bin/env python3
"""Manage the home Wi-Fis the photobox can join in home mode. Run on the Pi as root.

    home-wifi.py list
    home-wifi.py add ID SSID [--wpa3]   password on stdin (or typed at the prompt)
    home-wifi.py import ID SSID         take over an existing wpa_supplicant-wlan0.conf
    home-wifi.py remove ID

ID is a short name (a-z, 0-9, "-"). The settings screen offers every network
listed in [home_wifi] of config.toml (ID = "SSID"). The passwords are not
there but in /etc/wpa_supplicant/photobox-home-ID.conf, readable by root only;
netmode.sh points wpa_supplicant-wlan0.conf to the chosen one.

--wpa3 is for networks that accept WPA3 only; WPA2 and mixed ones need nothing.
"""

import argparse
import getpass
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

CONFIG = Path("/etc/photobox/config.toml")
WPA_DIR = Path("/etc/wpa_supplicant")
ACTIVE = WPA_DIR / "wpa_supplicant-wlan0.conf"
SECTION = "home_wifi"


def conf_path(wifi_id: str) -> Path:
    return WPA_DIR / f"photobox-home-{wifi_id}.conf"


def wpa_conf(ssid: str, password: str, wpa3: bool, country: str = "DE") -> str:
    head = f"ctrl_interface=DIR=/run/wpa_supplicant GROUP=netdev\ncountry={country}\n"
    # SSID as hex: any character is fine without quoting
    lines = [f"ssid={ssid.encode().hex()}", "scan_ssid=1"]
    if wpa3:
        head += "sae_pwe=2\n"
        lines += ["key_mgmt=SAE", "ieee80211w=2", 'sae_password="%s"' % password]
    else:
        psk = hashlib.pbkdf2_hmac("sha1", password.encode(), ssid.encode(), 4096, 32).hex()
        lines += ["key_mgmt=WPA-PSK", f"psk={psk}"]
    return head + "network={\n" + "".join(f"  {line}\n" for line in lines) + "}\n"


def set_entry(text: str, wifi_id: str, ssid: str | None) -> str:
    """config.toml text with ID = "SSID" in [home_wifi] set (or removed if ssid is None)."""
    lines = text.splitlines()
    header = next((i for i, line in enumerate(lines) if re.match(rf"\[{SECTION}\]\s*(#.*)?$", line)), None)
    if header is None:
        if ssid is None:
            return text
        lines += ["", f"[{SECTION}]"]
        header = len(lines) - 1
    end = next((i for i in range(header + 1, len(lines)) if lines[i].startswith("[")), len(lines))
    body = lines[header + 1 : end]
    entry = None if ssid is None else f"{wifi_id} = {json.dumps(ssid, ensure_ascii=False)}"
    at = next((i for i, line in enumerate(body) if re.match(rf"{re.escape(wifi_id)}\s*=", line)), None)
    if at is not None:
        body[at : at + 1] = [entry] if entry else []
    elif entry:
        while body and not body[-1].strip():
            body.pop()
        body.append(entry)
        if end < len(lines):
            body.append("")
    result = "\n".join(lines[: header + 1] + body + lines[end:]) + "\n"
    tomllib.loads(result)  # never write a broken config
    return result


def write_private(path: Path, text: str) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as fh:
        fh.write(text)
    tmp.replace(path)


def is_active(wifi_id: str) -> bool:
    return ACTIVE.is_symlink() and os.readlink(ACTIVE) == conf_path(wifi_id).name


def update_config(wifi_id: str, ssid: str | None) -> None:
    CONFIG.write_text(set_entry(CONFIG.read_text(), wifi_id, ssid))  # keeps owner and mode
    # not done here: quick restarts in a row make the kiosk miss its stop signal (90 s timeout)
    print("Saved. When done, show it on the touchscreen:  sudo systemctl restart photobox photobox-kiosk")


def main() -> None:
    parser = argparse.ArgumentParser(description="Home Wi-Fis of the photobox")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    for name in ("add", "import", "remove"):
        p = sub.add_parser(name)
        p.add_argument("id")
        if name != "remove":
            p.add_argument("ssid")
        if name == "add":
            p.add_argument("--wpa3", action="store_true", help="network accepts WPA3 only")
    args = parser.parse_args()
    if os.geteuid() != 0:
        sys.exit("Please run as root (sudo).")

    if args.command == "list":
        for wifi_id, ssid in tomllib.loads(CONFIG.read_text()).get(SECTION, {}).items():
            print(f"{'*' if is_active(wifi_id) else ' '} {wifi_id}: {ssid}")
        return
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.id):
        sys.exit("ID: only a-z, 0-9 and '-'")

    conf = conf_path(args.id)
    if args.command == "remove":
        if is_active(args.id):
            sys.exit("This Wi-Fi is selected right now; choose another one first.")
        update_config(args.id, None)
        conf.unlink(missing_ok=True)
        return
    if not 1 <= len(args.ssid.encode()) <= 32:
        sys.exit("SSID: 1 to 32 bytes")
    if args.command == "import":
        if ACTIVE.is_symlink() or not ACTIVE.is_file():
            sys.exit(f"{ACTIVE} is not a regular file, nothing to import")
        if conf.exists():
            sys.exit(f"{conf} already exists")
        ACTIVE.rename(conf)
        conf.chmod(0o600)
        ACTIVE.symlink_to(conf.name)
    else:
        password = getpass.getpass("Password: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\r\n")
        if not 8 <= len(password.encode()) <= 63:
            sys.exit("Password: 8 to 63 characters")
        write_private(conf, wpa_conf(args.ssid, password, args.wpa3))
        if is_active(args.id):  # new password for the Wi-Fi in use
            subprocess.run(["systemctl", "try-restart", "wpa_supplicant@wlan0.service"], check=False)
    update_config(args.id, args.ssid)


if __name__ == "__main__":
    main()

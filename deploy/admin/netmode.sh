#!/bin/bash
# Network mode of the built-in Wi-Fi (wlan0). Run as root by systemd:
#
#   netmode.sh apply                         at boot: apply the saved mode
#                                            (photobox-netmode.service)
#   netmode.sh set home[:ID]|standalone|photobox
#                                            save and apply (photobox-netmode@.service,
#                                            started by the settings screen)
#
# The built-in Wi-Fi has one radio, so it does one job at a time:
# home:       joins a home Wi-Fi (wpa_supplicant@wlan0, DHCP client), for maintenance.
#             home:ID picks one of several (see home-wifi.py); plain "home" is the last one.
# standalone: opens the admin Wi-Fi (photobox-admin-wifi.service) with its own
#             DHCP server in 192.168.73.0/24, for maintenance away from home.
# photobox:   opens the guest hotspot for phones (photobox-hotspot.service,
#             10.42.0.0/24, captive portal), for parties. No admin access over
#             Wi-Fi then: use the cable or switch the mode on the touchscreen.
#
# The booth itself never waits for any network.
set -euo pipefail

MODE_FILE=/etc/photobox/network-mode
MODES="home standalone photobox"
# /run wins over 20-wlan0.network in /etc (lower number) and is gone after a reboot
RUN_DIR=/run/systemd/network
ADMIN_NETWORK=10-photobox-wlan0-ap.network
GUEST_NETWORK=10-photobox-wlan0-guest.network

WPA_DIR=/etc/wpa_supplicant
WPA_ACTIVE=$WPA_DIR/wpa_supplicant-wlan0.conf

# last_home: "home:ID" of the home Wi-Fi chosen last, "home" if there is no choice
last_home() {
  local target
  target="$(readlink "$WPA_ACTIVE" 2>/dev/null || true)"
  if [[ "$target" =~ ^photobox-home-([a-z0-9-]+)\.conf$ ]]; then
    echo "home:${BASH_REMATCH[1]}"
  else
    echo home
  fi
}

# start_home MODE: join the chosen home Wi-Fi. Restarts wpa_supplicant only if
# the Wi-Fi changes, so a deploy over the home Wi-Fi keeps its connection.
start_home() {
  local conf="photobox-home-${1#home:}.conf"
  if [ "$1" != home ] && [ "$(readlink "$WPA_ACTIVE" 2>/dev/null || true)" != "$conf" ]; then
    # keep a hand-written config that was never imported
    if [ -f "$WPA_ACTIVE" ] && [ ! -L "$WPA_ACTIVE" ]; then mv "$WPA_ACTIVE" "$WPA_ACTIVE.orig"; fi
    ln -sfn "$conf" "$WPA_ACTIVE"
    systemctl restart wpa_supplicant@wlan0.service
  else
    systemctl start wpa_supplicant@wlan0.service
  fi
}

# use_network FILE|"": the networkd config for wlan0 in /run (none = home Wi-Fi)
use_network() {
  rm -f "$RUN_DIR/$ADMIN_NETWORK" "$RUN_DIR/$GUEST_NETWORK"
  case "$1" in
    "$ADMIN_NETWORK") install -D -m 644 "/opt/photobox/deploy/admin/$1" "$RUN_DIR/$1" ;;
    "$GUEST_NETWORK") install -D -m 644 "/opt/photobox/deploy/hotspot/$1" "$RUN_DIR/$1" ;;
  esac
  networkctl reload
}

apply() {
  local mode="$1"
  echo "Network mode: $mode"
  case "$mode" in
    home|home:*)
      systemctl stop photobox-admin-wifi.service photobox-hotspot.service || true
      use_network ""
      start_home "$mode"
      ;;
    standalone)
      systemctl stop wpa_supplicant@wlan0.service photobox-hotspot.service || true
      use_network "$ADMIN_NETWORK"
      systemctl start photobox-admin-wifi.service
      ;;
    photobox)
      systemctl stop wpa_supplicant@wlan0.service photobox-admin-wifi.service || true
      use_network "$GUEST_NETWORK"
      systemctl start photobox-hotspot.service
      ;;
  esac
  networkctl reconfigure wlan0 || true
}

valid() {
  if [[ "$1" =~ ^home:([a-z0-9][a-z0-9-]*)$ ]]; then
    [ -f "$WPA_DIR/photobox-home-${BASH_REMATCH[1]}.conf" ]
  else
    [[ " $MODES " == *" $1 "* ]]
  fi
}

case "${1:-}" in
  apply)
    mode="$(cat "$MODE_FILE" 2>/dev/null || true)"
    valid "$mode" || mode="$(last_home)"
    apply "$mode"
    ;;
  set)
    mode="${2:-}"
    valid "$mode" || { echo "usage: $0 set ${MODES// /|} (or home:ID, see home-wifi.py list)" >&2; exit 2; }
    if [ "$mode" = home ]; then mode="$(last_home)"; fi
    printf '%s\n' "$mode" > "$MODE_FILE.tmp"
    mv "$MODE_FILE.tmp" "$MODE_FILE"
    apply "$mode"
    ;;
  *)
    echo "usage: $0 apply | set ${MODES// /|}" >&2
    exit 2
    ;;
esac

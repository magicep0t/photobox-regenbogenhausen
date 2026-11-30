#!/bin/bash
# Network mode of the built-in Wi-Fi (wlan0). Run as root by systemd:
#
#   netmode.sh apply                         at boot: apply the saved mode
#                                            (photobox-netmode.service)
#   netmode.sh set home|standalone|photobox  save and apply (photobox-netmode@.service,
#                                            started by the settings screen)
#
# The built-in Wi-Fi has one radio, so it does one job at a time:
# home:       joins the home Wi-Fi (wpa_supplicant@wlan0, DHCP client), for maintenance.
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
    home)
      systemctl stop photobox-admin-wifi.service photobox-hotspot.service || true
      use_network ""
      systemctl start wpa_supplicant@wlan0.service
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

valid() { [[ " $MODES " == *" $1 "* ]]; }

case "${1:-}" in
  apply)
    mode="$(cat "$MODE_FILE" 2>/dev/null || true)"
    valid "$mode" || mode=home
    apply "$mode"
    ;;
  set)
    mode="${2:-}"
    valid "$mode" || { echo "usage: $0 set ${MODES// /|}" >&2; exit 2; }
    printf '%s\n' "$mode" > "$MODE_FILE.tmp"
    mv "$MODE_FILE.tmp" "$MODE_FILE"
    apply "$mode"
    ;;
  *)
    echo "usage: $0 apply | set ${MODES// /|}" >&2
    exit 2
    ;;
esac

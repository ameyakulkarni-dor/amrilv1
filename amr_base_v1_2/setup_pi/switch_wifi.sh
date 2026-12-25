#!/usr/bin/env bash
# AMRIL V1.2 — Quick Wi-Fi Mode Switcher (Hotspot <-> Client Wi-Fi for updates)
# Usage:
#   sudo ./switch_wifi.sh hotspot
#   sudo ./switch_wifi.sh client "MyHomeWiFi" "MyPassword"

set -euo pipefail

MODE="${1:-}"
CON_NAME="amril-hotspot"

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  echo "Please run with sudo: sudo $0 ..."
  exit 1
fi

case "$MODE" in
  hotspot)
    nmcli connection up "$CON_NAME"
    echo "Switched to AMRIL-Bot hotspot (http://10.42.0.1:8080)"
    ;;
  client)
    SSID="${2:-}"
    PASS="${3:-}"
    if [ -z "$SSID" ]; then
      echo "Usage: sudo $0 client \"<WiFi_SSID>\" \"<WiFi_Password>\""
      exit 1
    fi
    nmcli connection down "$CON_NAME" 2>/dev/null || true
    if [ -n "$PASS" ]; then
      nmcli device wifi connect "$SSID" password "$PASS"
    else
      nmcli device wifi connect "$SSID"
    fi
    echo "Connected to $SSID. Current IP:"
    hostname -I
    ;;
  *)
    echo "Usage:"
    echo "  sudo $0 hotspot"
    echo "  sudo $0 client \"<WiFi_SSID>\" \"<WiFi_Password>\""
    exit 1
    ;;
esac

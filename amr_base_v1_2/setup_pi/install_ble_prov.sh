#!/usr/bin/env bash
# AMRIL V1.2 — Install & Enable Bluetooth (BLE) Wi-Fi Provisioning Service
# Advertises "AMRIL-Setup" over BLE so the AMRIL Android app can configure
# persistent Wi-Fi credentials and retrieve the Raspberry Pi's live IP + SSH command.
#
# Usage (on Raspberry Pi 4, Ubuntu 22.04):
#   chmod +x install_ble_prov.sh
#   sudo ./install_ble_prov.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  echo "Please run with sudo: sudo $0"
  exit 1
fi

echo "=== 1. Checking BlueZ & Python D-Bus / GLib packages ==="
MISSING_PKGS=()
for pkg in bluez python3-dbus python3-gi; do
  if ! dpkg -s "$pkg" >/dev/null 2>&1; then
    MISSING_PKGS+=("$pkg")
  fi
done

if [ "${#MISSING_PKGS[@]}" -gt 0 ]; then
  echo "Installing missing packages: ${MISSING_PKGS[*]}"
  apt-get update -qq
  apt-get install -y "${MISSING_PKGS[@]}"
else
  echo "All required packages (bluez, python3-dbus, python3-gi) are already installed."
fi

echo "=== 2. Enabling Bluetooth service ==="
rfkill unblock bluetooth 2>/dev/null || true
systemctl enable --now bluetooth.service

echo "=== 3. Installing & starting amril-ble-prov.service ==="
chmod +x "$SCRIPT_DIR/amril_ble_prov.py"
cp "$SCRIPT_DIR/amril-ble-prov.service" /etc/systemd/system/amril-ble-prov.service
systemctl daemon-reload
systemctl enable --now amril-ble-prov.service

echo ""
echo "SUCCESS! AMRIL V1.2 BLE Wi-Fi Provisioning is active."
echo "  BLE Name   : AMRIL-Setup"
echo "  Service    : amril-ble-prov.service"
echo "  Check state: sudo systemctl status amril-ble-prov"
echo "  Live logs  : journalctl -u amril-ble-prov -f"
echo "  Stop       : sudo systemctl stop amril-ble-prov"

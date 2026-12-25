#!/usr/bin/env bash
# AMRIL V1.2 — Install udev serial rules + systemd auto-start on boot
# Installs & enables:
#   - amril-v1_2.service     (ROS 2 + Web Dashboard on port 8080)
#   - amril-captive.service  (Captive Portal on port 80)
#   - amril-ble-prov.service (Bluetooth BLE Wi-Fi Provisioning: "AMRIL-Setup")
#
# Usage (on Raspberry Pi 4):
#   chmod +x install_autostart.sh
#   sudo ./install_autostart.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_DIR="$(dirname "$SCRIPT_DIR")"

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  echo "Please run with sudo: sudo $0"
  exit 1
fi

echo "=== 1. Installing udev rules for /dev/amril_esp32 and /dev/amril_lidar ==="
cp "$PKG_DIR/config/99-amril-v1_2.rules" /etc/udev/rules.d/99-amril-v1_2.rules
udevadm control --reload-rules
udevadm trigger

echo "=== 2. Creating /etc/default/amril-v1_2 (if not present) ==="
if [ ! -f /etc/default/amril-v1_2 ]; then
  cat <<'EOF' > /etc/default/amril-v1_2
# AMRIL V1.2 Boot Service Configuration
AMRIL_LAUNCH_FILE=mapping_v1_2.launch.py
AMRIL_PORT=8080
# Optional PIN lock for shared networks (leave blank for open hotspot control)
AMRIL_PIN=
EOF
fi

echo "=== 3. Installing captive_portal.py to /usr/local/bin/amril-captive-portal.py ==="
install -m 0755 "$SCRIPT_DIR/captive_portal.py" /usr/local/bin/amril-captive-portal.py

echo "=== 4. Installing & enabling amril-v1_2, amril-captive, and amril-ble-prov services ==="
chmod +x "$SCRIPT_DIR/amril_ble_prov.py"
cp "$SCRIPT_DIR/amril-v1_2.service" /etc/systemd/system/amril-v1_2.service
cp "$SCRIPT_DIR/amril-captive.service" /etc/systemd/system/amril-captive.service
cp "$SCRIPT_DIR/amril-ble-prov.service" /etc/systemd/system/amril-ble-prov.service
systemctl daemon-reload
systemctl enable amril-v1_2.service amril-captive.service amril-ble-prov.service

echo ""
echo "SUCCESS! AMRIL V1.2 rover, captive portal, and BLE Wi-Fi provisioning will auto-start on boot."
echo "  Note: If BlueZ/dbus packages are not yet installed, run: sudo ./install_ble_prov.sh"
echo "  Start now  : sudo systemctl start amril-v1_2 amril-captive amril-ble-prov"
echo "  Check state: sudo systemctl status amril-v1_2 amril-captive amril-ble-prov"
echo "  Rover logs : journalctl -u amril-v1_2 -f"
echo "  Portal logs: journalctl -u amril-captive -f"
echo "  BLE logs   : journalctl -u amril-ble-prov -f"
echo "  Stop       : sudo systemctl stop amril-v1_2 amril-captive amril-ble-prov"

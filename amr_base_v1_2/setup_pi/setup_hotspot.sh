#!/usr/bin/env bash
# AMRIL V1.2 — Configure Raspberry Pi 4 as a Dedicated Wi-Fi Hotspot (AP Mode)
# Broadcasts SSID "AMRIL-Bot" at fixed IP 10.42.0.1 with automatic DHCP & boot autostart.
#
# Usage (on Raspberry Pi 4, Ubuntu 22.04):
#   chmod +x setup_hotspot.sh
#   sudo ./setup_hotspot.sh
# Optional overrides:
#   sudo SSID="AMRIL-Bot" PASS="amril1234" ./setup_hotspot.sh

set -euo pipefail

SSID="${SSID:-AMRIL-Bot}"
PASS="${PASS:-amril1234}"
CON_NAME="amril-hotspot"
IFACE="${IFACE:-wlan0}"
STATIC_IP="10.42.0.1/24"

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  echo "Please run with sudo: sudo $0"
  exit 1
fi

if [ "${#PASS}" -lt 8 ]; then
  echo "Error: WPA2 password must be at least 8 characters."
  exit 1
fi

echo "=== Installing NetworkManager, dnsmasq-base & avahi-daemon ==="
apt-get update -qq
apt-get install -y network-manager dnsmasq-base avahi-daemon

systemctl enable --now NetworkManager
systemctl enable --now avahi-daemon

# Remove any existing amril-hotspot profile so this script is idempotent
nmcli connection delete "$CON_NAME" 2>/dev/null || true

echo "=== Creating persistent Wi-Fi Access Point: $SSID ($STATIC_IP) ==="
nmcli connection add \
  type wifi \
  ifname "$IFACE" \
  con-name "$CON_NAME" \
  autoconnect yes \
  autoconnect-priority 100 \
  ssid "$SSID"

nmcli connection modify "$CON_NAME" \
  802-11-wireless.mode ap \
  802-11-wireless.band bg \
  802-11-wireless.channel 6 \
  ipv4.method shared \
  ipv4.addresses "$STATIC_IP" \
  ipv6.method ignore \
  wifi-sec.key-mgmt wpa-psk \
  wifi-sec.psk "$PASS"

echo "=== Bringing up $SSID hotspot ==="
nmcli connection up "$CON_NAME"

echo ""
echo "SUCCESS! AMRIL Hotspot is active."
echo "  Wi-Fi SSID : $SSID"
echo "  Password   : $PASS"
echo "  Bot App URL: http://10.42.0.1:8080  (or http://amril.local:8080)"
echo "  SSH on AP  : ssh amril@10.42.0.1"

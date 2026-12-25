#!/usr/bin/env bash
# AMRIL V1.2 — Configure Raspberry Pi 4 as a Standalone Wi-Fi Access Point + Captive Portal
# Broadcasts SSID "AMRIL-Bot" at fixed IP 10.42.0.1/24 with automatic DHCP,
# captive-portal DNS redirect, and boot autostart.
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
AP_IP="${STATIC_IP%%/*}"
DNSMASQ_DIR="/etc/NetworkManager/dnsmasq-shared.d"
CAPTIVE_DNS_CONF="${DNSMASQ_DIR}/amril-captive.conf"

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  echo "Please run with sudo: sudo $0"
  exit 1
fi

if [ "${#PASS}" -lt 8 ]; then
  echo "Error: WPA2 password must be at least 8 characters."
  exit 1
fi

echo "=== 1. Checking NetworkManager, dnsmasq-base & avahi-daemon ==="
if ! command -v nmcli >/dev/null 2>&1 || ! dpkg -s dnsmasq-base avahi-daemon >/dev/null 2>&1; then
  apt-get update -qq
  apt-get install -y network-manager dnsmasq-base avahi-daemon
else
  echo "Already installed: network-manager, dnsmasq-base, avahi-daemon"
fi

rfkill unblock wifi 2>/dev/null || true
systemctl enable --now NetworkManager
systemctl enable --now avahi-daemon

echo "=== 2. Configuring Captive Portal DNS ($CAPTIVE_DNS_CONF) ==="
mkdir -p "$DNSMASQ_DIR"
cat <<EOF > "$CAPTIVE_DNS_CONF"
# AMRIL V1.2 Captive Portal & Local Domain DNS Configuration
# Resolves amril.bot and all unmatched domains to the Raspberry Pi AP IP
# so Android, iOS, and Windows immediately trigger the captive portal sheet.
address=/amril.bot/${AP_IP}
address=/#/${AP_IP}
EOF

# Remove any existing amril-hotspot profile so this script is idempotent
nmcli connection delete "$CON_NAME" 2>/dev/null || true

echo "=== 3. Creating persistent Wi-Fi Access Point: $SSID ($STATIC_IP) ==="
nmcli connection add \
  type wifi \
  ifname "$IFACE" \
  con-name "$CON_NAME" \
  autoconnect yes \
  ssid "$SSID"

nmcli connection modify "$CON_NAME" \
  connection.autoconnect-priority 100 \
  802-11-wireless.mode ap \
  802-11-wireless.band bg \
  802-11-wireless.channel 6 \
  ipv4.method shared \
  ipv4.addresses "$STATIC_IP" \
  ipv6.method ignore \
  wifi-sec.key-mgmt wpa-psk \
  wifi-sec.proto rsn \
  wifi-sec.pairwise ccmp \
  wifi-sec.group ccmp \
  wifi-sec.psk "$PASS"

echo "=== 4. Bringing up $SSID hotspot ==="
echo "(Note: if you are connected over Wi-Fi SSH, SSH will disconnect now as wlan0 switches to AP mode.)"
nmcli connection up "$CON_NAME"

echo ""
echo "SUCCESS! AMRIL Standalone Access Point & Captive Portal DNS are active."
echo "  Wi-Fi SSID     : $SSID"
echo "  Password       : $PASS"
echo "  Static AP IP   : $STATIC_IP"
echo "  Captive DNS    : $CAPTIVE_DNS_CONF"
echo "  Captive Portal : http://${AP_IP}/  (or http://amril.bot/)"
echo "  Web Dashboard  : http://${AP_IP}:8080  (or http://amril.bot:8080)"
echo "  Android App URI: amril://open"
echo "  SSH on AP      : ssh amril@${AP_IP}"
echo ""
echo "Next step: run 'sudo ./install_autostart.sh' to enable amril-v1_2 and amril-captive at boot."

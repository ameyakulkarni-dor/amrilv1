# AMRIL V1.2 — Standalone Deployment Guide

This guide walks through turning the Raspberry Pi 4 into a **self-contained Wi-Fi Access Point with automatic Captive Portal**, installing the **AMRIL V1.2 Android app**, connecting **iOS / laptop users** to the traditional Web Dashboard, and switching back to home/college Wi-Fi when you need internet access for updates.

---

## 1. Enable Raspberry Pi Standalone AP + Captive Portal

Run these commands once on the Raspberry Pi 4 (Ubuntu 22.04) from `amr_base_v1_2/setup_pi/`:

```bash
cd ~/ws/src/amr_base_v1_2/setup_pi
chmod +x setup_hotspot.sh install_autostart.sh switch_wifi.sh captive_portal.py

# 1) Create the persistent "AMRIL-Bot" Wi-Fi Access Point + captive-portal DNS
sudo ./setup_hotspot.sh

# 2) Install udev rules + enable both systemd services at boot:
#    - amril-v1_2.service    (ROS 2 + Web Dashboard on port 8080)
#    - amril-captive.service (Captive Portal on port 80)
sudo ./install_autostart.sh

# 3) Start both services right now (or reboot to test full autostart)
sudo systemctl start amril-v1_2 amril-captive
```

### Default Access Point Settings
| Setting | Value |
|---|---|
| **Wi-Fi SSID** | `AMRIL-Bot` (override with `SSID=...`) |
| **WPA2 Password** | `amril1234` (override with `PASS=...`, min 8 chars) |
| **Static Pi IP** | `10.42.0.1/24` (DHCP via NetworkManager `shared`) |
| **Captive Portal DNS** | `/etc/NetworkManager/dnsmasq-shared.d/amril-captive.conf` (`amril.bot` + wildcard `#` -> `10.42.0.1`) |
| **Captive Portal URL** | `http://10.42.0.1/` (or `http://amril.bot/`) |
| **Web Dashboard URL** | `http://10.42.0.1:8080` (or `http://amril.bot:8080`) |
| **Android Deep Link** | `amril://open` |
| **SSH over AP** | `ssh amril@10.42.0.1` |

### Quick Verification on the Pi
```bash
sudo systemctl status amril-v1_2 amril-captive
curl -i http://10.42.0.1/generate_204       # Expect HTTP 302 -> http://10.42.0.1/
curl -i http://10.42.0.1/hotspot-detect.html # Expect HTTP 200 (AMRIL landing page)
curl -s http://10.42.0.1/health             # Expect {"status": "ok", ...}
```

---

## 2. Install & Use `AMRIL-v1.2.apk` on Android

1. **Transfer `AMRIL-v1.2.apk`** to your Android phone (via USB, Nearby Share, Google Drive, or your build machine).
2. **Install the APK**: tap `AMRIL-v1.2.apk` in your Files app. If prompted, allow **Install unknown apps** for your file manager/browser.
3. **Connect to `AMRIL-Bot`**: open Android Wi-Fi settings and join `AMRIL-Bot` (password: `amril1234`).
4. **Tap the Captive Portal notification** (*"Sign in to Wi-Fi network"*):
   - Tap **Open AMRIL Android App** (`amril://open`) to launch the native Android app directly.
   - Or tap **Open Web Dashboard** (`http://10.42.0.1:8080`) as a browser fallback.
5. **Tip for Android "No Internet" prompt**: if Android asks whether to stay connected without internet, tap **Keep / Use network as is** so your phone stays on `AMRIL-Bot` instead of falling back to mobile data.

---

## 3. Connect on iOS (iPhone / iPad) or Laptop

The traditional Web Dashboard in `amr_base_v1_2/web/` remains 100% intact for iOS and desktop browsers.

1. Open **Settings -> Wi-Fi** and join **`AMRIL-Bot`** (password: `amril1234`).
2. The iOS Captive Portal sheet opens automatically with the AMRIL landing page.
3. Tap **Open AMRIL Web Dashboard** (`http://10.42.0.1:8080`), or tap **Cancel -> Use Without Internet** and open **Safari** to `http://10.42.0.1:8080` (or `http://amril.bot:8080`).
4. *(Optional)* In Safari, tap **Share -> Add to Home Screen** to pin AMRIL as a full-screen web app icon on iOS.

---

## 4. Switch Back to Home / College Wi-Fi for Updates

When you need internet access on the Raspberry Pi (for `apt update`, `git pull`, or ROS 2 package installs), use `switch_wifi.sh`:

```bash
cd ~/ws/src/amr_base_v1_2/setup_pi

# Switch Pi from AP mode to your home/college Wi-Fi
sudo ./switch_wifi.sh client "YourWiFiName" "YourWiFiPassword"
```

After updating your code or packages:
```bash
# Example rebuild (if ROS 2 packages changed)
cd ~/ws && colcon build --packages-select amr_base_v1_2

# Switch back to standalone AMRIL-Bot Access Point mode
cd ~/ws/src/amr_base_v1_2/setup_pi
sudo ./switch_wifi.sh hotspot
```

> **Note:** `amril-hotspot` has `autoconnect-priority 100`, so on the next reboot the Pi will automatically come back up in standalone `AMRIL-Bot` AP mode with both `amril-v1_2` and `amril-captive` running.

---

## 5. Troubleshooting

- **Captive portal popup doesn't appear automatically**:
  - Verify `amril-captive.service` is active: `sudo systemctl status amril-captive`
  - Verify `/etc/NetworkManager/dnsmasq-shared.d/amril-captive.conf` exists and restart the hotspot: `sudo nmcli connection down amril-hotspot && sudo nmcli connection up amril-hotspot`
  - You can always browse directly to `http://10.42.0.1/` or `http://10.42.0.1:8080`.
- **Port 80 already in use**:
  - Check what is bound to port 80: `sudo ss -tlnp | grep :80` (stop Apache/Nginx if installed: `sudo systemctl disable --now nginx apache2`).
- **View live logs**:
  - Rover service: `journalctl -u amril-v1_2 -f`
  - Captive portal: `journalctl -u amril-captive -f`

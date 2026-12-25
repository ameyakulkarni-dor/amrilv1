# AMRIL V1.2 — Standalone Deployment & BLE Wi-Fi Provisioning Guide

This guide walks through turning the Raspberry Pi 4 into a **self-contained Wi-Fi Access Point with automatic Captive Portal**, enabling **Bluetooth (BLE) Wi-Fi Provisioning** so you can connect the Pi to any Wi-Fi network from the AMRIL Android app, connecting **iOS / laptop users** to the traditional Web Dashboard, and switching between Wi-Fi modes.

---

## 1. Enable Raspberry Pi Standalone AP, Captive Portal & BLE Provisioning

Run these commands once on the Raspberry Pi 4 (Ubuntu 22.04) from `amr_base_v1_2/setup_pi/`:

```bash
cd ~/amrilv1_repo/amr_base_v1_2/setup_pi
chmod +x setup_hotspot.sh install_autostart.sh install_ble_prov.sh switch_wifi.sh captive_portal.py amril_ble_prov.py

# 1) Create the persistent "AMRIL-Bot" Wi-Fi Access Point + captive-portal DNS (priority 100 fallback)
sudo ./setup_hotspot.sh

# 2) Install BlueZ/D-Bus dependencies + enable & start BLE Wi-Fi Provisioning ("AMRIL-Setup")
sudo ./install_ble_prov.sh

# 3) Install udev rules + enable all systemd services at boot:
#    - amril-v1_2.service     (ROS 2 + Web Dashboard on port 8080)
#    - amril-captive.service  (Captive Portal on port 80)
#    - amril-ble-prov.service (Bluetooth BLE Wi-Fi Provisioning)
sudo ./install_autostart.sh

# 4) Start all services right now (or reboot to test full autostart)
sudo systemctl start amril-v1_2 amril-captive amril-ble-prov
```

### Default Access Point & BLE Settings
| Setting | Value |
|---|---|
| **Wi-Fi AP SSID** | `AMRIL-Bot` (override with `SSID=...`, autoconnect priority `100`) |
| **WPA2 Password** | `amril1234` (override with `PASS=...`, min 8 chars) |
| **Static AP IP** | `10.42.0.1/24` (DHCP via NetworkManager `shared`) |
| **Captive Portal DNS** | `/etc/NetworkManager/dnsmasq-shared.d/amril-captive.conf` (`amril.bot` + wildcard `#` -> `10.42.0.1`) |
| **Captive Portal URL** | `http://10.42.0.1/` (or `http://amril.bot/`) |
| **Web Dashboard URL** | `http://10.42.0.1:8080` (or `http://amril.bot:8080`) |
| **Android Deep Link** | `amril://open` |
| **BLE Local Name** | `AMRIL-Setup` (Service UUID `6e400001-b5a3-f393-e0a9-e50e24dcca9e`) |
| **SSH over AP** | `ssh amril@10.42.0.1` |

### Quick Verification on the Pi
```bash
sudo systemctl status amril-v1_2 amril-captive amril-ble-prov
python3 amril_ble_prov.py --selftest         # Pure-Python BLE protocol/parser selftest
curl -i http://10.42.0.1/generate_204        # Expect HTTP 302 -> http://10.42.0.1/
curl -i http://10.42.0.1/hotspot-detect.html # Expect HTTP 200 (AMRIL landing page)
curl -s http://10.42.0.1/health              # Expect {"status": "ok", ...}
```

---

## 2. Bluetooth (BLE) Wi-Fi Provisioning (Zero-Monitor Setup)

With `amril-ble-prov.service` running, you can power on the Pi anywhere (home, college lab, demo hall) and connect it to any Wi-Fi network without a monitor, keyboard, or SSH:

1. **Power on the Raspberry Pi** — it automatically advertises **`AMRIL-Setup`** over Bluetooth LE.
2. **Open the AMRIL V1.2 Android app** and tap **Bluetooth Wi-Fi Setup** (in the top bar / Maps & Bot tab / offline banner).
3. **Scan & Connect** to **`AMRIL-Setup`** (allow Bluetooth permission when prompted).
4. **Pick a Wi-Fi network** from the live scan list (or enter an SSID & password manually) and tap **Connect Bot to Wi-Fi**:
   - The Pi connects via `nmcli` and saves the network with **`autoconnect-priority 200`**, so it remembers this Wi-Fi across reboots.
   - If that Wi-Fi is unavailable on a future boot, NetworkManager automatically falls back to **`AMRIL-Bot`** (priority `100`).
5. **View IP & SSH Command** — once connected, the app displays:
   - The Pi's live Wi-Fi IP (e.g. `192.168.1.42`)
   - A 1-tap copyable SSH command (`ssh amril@192.168.1.42`)
   - **Connect App to Bot Now**, which switches the app's URL to `http://<ip>:8080` and starts live control immediately!
6. You can also tap **Switch to Bot Hotspot (AMRIL-Bot)** inside the BLE modal at any time to return the Pi to standalone AP mode (`10.42.0.1`).

---

## 3. Install & Use `AMRIL-v1.2.apk` on Android

1. **Transfer `AMRIL-v1.2.apk`** to your Android phone (via USB, Nearby Share, Google Drive, or GitHub Actions release artifact).
2. **Install the APK**: tap `AMRIL-v1.2.apk` in your Files app. If prompted, allow **Install unknown apps** for your file manager/browser.
3. **Connect directly via `AMRIL-Bot` AP** (or use BLE Wi-Fi Setup above):
   - Open Android Wi-Fi settings and join `AMRIL-Bot` (password: `amril1234`).
   - Tap the Captive Portal notification (*"Sign in to Wi-Fi network"*) -> tap **Open AMRIL Android App** (`amril://open`), or **Open Web Dashboard** (`http://10.42.0.1:8080`) as a browser fallback.
4. **Tip for Android "No Internet" prompt**: if Android asks whether to stay connected without internet, tap **Keep / Use network as is** so your phone stays on `AMRIL-Bot`.

---

## 4. Connect on iOS (iPhone / iPad) or Laptop

The traditional Web Dashboard in `amr_base_v1_2/web/` remains 100% intact for iOS and desktop browsers.

1. Open **Settings -> Wi-Fi** and join **`AMRIL-Bot`** (password: `amril1234`).
2. The iOS Captive Portal sheet opens automatically with the AMRIL landing page.
3. Tap **Open AMRIL Web Dashboard** (`http://10.42.0.1:8080`), or tap **Cancel -> Use Without Internet** and open **Safari** to `http://10.42.0.1:8080` (or `http://amril.bot:8080`).
4. *(Optional)* In Safari, tap **Share -> Add to Home Screen** to pin AMRIL as a full-screen web app icon on iOS.

---

## 5. Manual CLI Wi-Fi Switching (`switch_wifi.sh`)

If you already have SSH access and want to switch Wi-Fi modes from the terminal:

```bash
cd ~/amrilv1_repo/amr_base_v1_2/setup_pi

# Switch Pi from AP mode to home/college Wi-Fi
sudo ./switch_wifi.sh client "YourWiFiName" "YourWiFiPassword"

# Switch back to standalone AMRIL-Bot Access Point mode
sudo ./switch_wifi.sh hotspot
```

---

## 6. Troubleshooting

- **BLE `AMRIL-Setup` not showing up in Android scan**:
  - Check service & adapter: `sudo systemctl status bluetooth amril-ble-prov` and `bluetoothctl show`
  - Unblock Bluetooth if rfkill blocked: `sudo rfkill unblock bluetooth && sudo systemctl restart amril-ble-prov`
  - View BLE logs: `journalctl -u amril-ble-prov -f`
- **Captive portal popup doesn't appear automatically**:
  - Verify `amril-captive.service` is active: `sudo systemctl status amril-captive`
  - Verify `/etc/NetworkManager/dnsmasq-shared.d/amril-captive.conf` exists and restart the hotspot: `sudo nmcli connection down amril-hotspot && sudo nmcli connection up amril-hotspot`
  - You can always browse directly to `http://10.42.0.1/` or `http://10.42.0.1:8080`.
- **Port 80 already in use**:
  - Check what is bound to port 80: `sudo ss -tlnp | grep :80` (stop Apache/Nginx if installed: `sudo systemctl disable --now nginx apache2`).
- **View live logs**:
  - Rover service: `journalctl -u amril-v1_2 -f`
  - Captive portal: `journalctl -u amril-captive -f`
  - BLE provisioning: `journalctl -u amril-ble-prov -f`

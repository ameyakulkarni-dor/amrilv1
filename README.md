# AMRIL V1.1 — Autonomous Mobile File Rover

[![Version](https://img.shields.io/badge/Release-AMRIL_V1.1-0A84FF)](#)
[![ROS 2](https://img.shields.io/badge/ROS_2-Humble_LTS-22314E?logo=ros&logoColor=white)](https://docs.ros.org/en/humble/)
[![Platform](https://img.shields.io/badge/Platform-Raspberry_Pi_4_(8GB)-C51A4A?logo=raspberrypi&logoColor=white)](https://www.raspberrypi.com/)
[![Microcontroller](https://img.shields.io/badge/Microcontroller-ESP32-E7352C?logo=espressif&logoColor=white)](https://www.espressif.com/)
[![Sensor](https://img.shields.io/badge/LiDAR-YDLIDAR_X2-0A84FF)](https://www.ydlidar.com/)
[![Status](https://img.shields.io/badge/Status-Bench_%26_Sim_Verified-yellow)](#)

> **Versioning Roadmap**: **V1.1** (current: L298N hardware + safety/security hardening) → **V1.2** (BTS7960 MOSFET motor driver upgrade) → **V2.0** (final field-deployable release). Internal ROS package/file names remain `amr_base_v2` for compatibility.

An autonomous mobile robot designed for school staff rooms and offices to carry small payloads (file folders, documents, books) between teacher desks and stations.

Built on **ROS 2 Humble**, **Raspberry Pi 4**, **ESP32**, **L298N Dual H-Bridge**, **Johnson 100 RPM DC Gear Motors with Quadrature Encoders**, and **YDLIDAR X2 (360° 2D LiDAR)**.

---

## 🌟 Key Features

- **📱 Zero-Dependency Web Mission Control**:
  - Fully responsive web interface served directly from the Pi on port `8080`.
  - Accessible from any smartphone, tablet, or laptop on the local Wi-Fi.
  - Zero heavy external dependencies (pure HTML5 Canvas + vanilla JavaScript).
- **🗺️ Live Interactive SLAM & Costmap Visualizer**:
  - Live 2 Hz map rendering with robot pose, laser scans, and planned path overlay.
  - Interactive tap & drag to set navigation goals with heading arrows (`NavigateToPose`).
- **🛑 Dedicated Safety & Security (V1.1 Hardened)**:
  - Sequence-tracked Emergency Stop (cancels even in-flight goals accepted after STOP; always accessible without PIN).
  - Dead-man joystick timeout (auto-stops within 350 ms of release) + 400 ms ESP32 serial watchdog.
  - Sanitized `/api/save_map` paths, XSS-safe DOM rendering, optional `AMRIL_PIN` Wi-Fi control lock, and strict serial-port binding (`auto_scan_ports: false`).
  - *Note*: `open_loop: true` (default for L298N) bypasses ESP32 closed-loop stall detection; `TOF_SENSOR_ENABLED` is `false` until a physical ToF sensor is wired to `GPIO 23`.
- **📍 Per-Map Named Places & Return-Home**:
  - Save, manage, and label desk locations (e.g. *Teacher Desk 1*, *Principal Office*, *Print Station*).
  - One-click *Go to Home* docking button.
- **📦 Multi-Station File Delivery Workflow**:
  - Autonomous multi-station route state machine:
    1. Navigate to Station A (Pickup Desk).
    2. Wait for file loading and teacher confirmation via the web UI.
    3. Autonomously navigate to Station B (Drop-off Desk).
- **⚙️ Pi 4 & L298N Hardware Optimizations**:
  - Nav2 Behavior Tree tick rate tuned to 10 Hz (eliminates Pi 4 CPU exhaustion).
  - Open-loop direct feedforward duty mode (`min_duty: 0.45`) to overcome Johnson gearbox static friction and L298N voltage drop.
  - Auto-fault recovery on command dispatch.

---

## 📐 System Architecture

```text
[ Web Browser (Phone / Laptop) ]
               │
               │ HTTP / WebSocket (:8080)
               ▼
┌─────────────────────────────────────────────────────────────┐
│                   Raspberry Pi 4 (Ubuntu 22.04)             │
│                                                             │
│  [dashboard_node_v2] ── /cmd_vel ──▶ [base_driver_v2]      │
│          ▲                                   │              │
│          │ /map, /odom, /plan                │ Serial       │
│          │                                   │ 115200 baud  │
│  [SLAM Toolbox / Nav2]                       ▼              │
│          ▲                           [ /dev/ttyUSB1 ]       │
│          │ /scan                             │              │
│  [ydlidar_ros2_driver]                       │              │
│          │                                   │              │
└──────────┼───────────────────────────────────┼──────────────┘
           │ USB (/dev/ttyUSB0)                │ USB
           ▼                                   ▼
    [ YDLIDAR X2 ]                    ┌──────────────────┐
                                      │ ESP32 Controller │
                                      └────────┬─────────┘
                                               │ ENA/ENB, IN1-IN4
                                               ▼
                                      ┌──────────────────┐
                                      │  L298N Driver    │
                                      └────────┬─────────┘
                                               │ OUT1-OUT4 (12V)
                                               ▼
                                      [ Johnson DC Motors ]
                                      [ Quadrature Encoders ]
```

---

## 🔌 Hardware Wiring & Pinout

### 1. L298N Dual H-Bridge Motor Driver
*Ensure the two jumper caps on **ENA** and **ENB** are removed.*

| Function | ESP32 GPIO | L298N Pin | Description |
| :--- | :--- | :--- | :--- |
| **Left Motor Speed (PWM)** | `GPIO 25` | **ENA** | PWM Channel 0 (2 kHz, 8-bit) |
| **Left Motor Dir 1** | `GPIO 26` | **IN1** | Digital Output |
| **Left Motor Dir 2** | `GPIO 27` | **IN2** | Digital Output |
| **Right Motor Dir 1** | `GPIO 14` | **IN3** | Digital Output |
| **Right Motor Dir 2** | `GPIO 12` | **IN4** | Digital Output |
| **Right Motor Speed (PWM)**| `GPIO 13` | **ENB** | PWM Channel 1 (2 kHz, 8-bit) |
| **Motor Power** | — | **12V** | 12V Battery Positive Terminal |
| **Common Ground** | **GND** | **GND** | Common ground (ESP32, Battery -, L298N) |

### 2. Johnson Motor Quadrature Encoders

| Encoder Pin | ESP32 Pin | Logic Level & Notes |
| :--- | :--- | :--- |
| **Left Wheel Phase A** | `GPIO 34` | 3.3V Logic (Input-only, external pull-up on encoder PCB) |
| **Left Wheel Phase B** | `GPIO 35` | 3.3V Logic (Input-only, external pull-up on encoder PCB) |
| **Right Wheel Phase A** | `GPIO 32` | 3.3V Logic (Internal pull-up enabled) |
| **Right Wheel Phase B** | `GPIO 33` | 3.3V Logic (Internal pull-up enabled) |
| **Encoder VCC** | **3V3** | **ESP32 3.3V Rail only** (Do not connect to 5V!) |
| **Encoder GND** | **GND** | ESP32 GND |

### 3. Sensors & Peripherals
- **YDLIDAR X2**: USB data cable connected to Pi 4 USB3 port; auxiliary USB power connected.
- **Future ToF Obstacle Hook**: Active-LOW digital proximity output connected to `GPIO 23`.

---

## 📁 Repository Structure

```
.
├── README.md                          # Project documentation and guide
├── README_V2.md                       # Comprehensive V2 reference guide
├── CHANGES_V1_TO_V2.md                # Detailed changelog from V1 to V2
├── CHECKLIST_V2.md                    # Hardware validation checklist
├── esp32_l298n_enc_v2/
│   └── esp32_l298n_enc_v2.ino         # ESP32 firmware (PWM, quadrature ISRs, safety)
└── amr_base_v2/                       # ROS 2 Humble package
    ├── package.xml
    ├── setup.py
    ├── setup.cfg
    ├── amr_base_v2/                   # Python source nodes
    │   ├── base_core_v2.py            # Kinematics and odometry math
    │   ├── base_driver_v2.py          # Serial hardware interface & TF publisher
    │   ├── dashboard_node_v2.py       # Web server, REST API, & Nav2 client
    │   ├── map_coords_v2.py           # Pixel/world conversions & area algorithms
    │   ├── nav2_patch_v2.py           # Dotted parameter patch utility
    │   └── place_store_v2.py          # JSON place persistence
    ├── config/                        # Tuned ROS 2 parameters
    │   ├── base_v2.yaml               # Wheel geometry, ports, and motor settings
    │   ├── nav2_overrides_v2.yaml     # 10 Hz Behavior Tree, speeds, costmaps
    │   ├── slam_toolbox_v2.yaml       # Fast 2 Hz mapping configuration
    │   └── ydlidar_x2_v2.yaml         # Laser scanner configuration
    ├── launch/                        # ROS 2 launch files
    │   ├── base_v2.launch.py          # Base driver only
    │   ├── lidar_v2.launch.py         # LiDAR and base_link->laser_frame TF
    │   ├── mapping_v2.launch.py       # Base + LiDAR + SLAM Toolbox + Dashboard + Nav2
    │   └── navigation_v2.launch.py    # Autonomous navigation with saved map
    ├── web/                           # Mission Control Web UI
    │   ├── index.html                 # Responsive dashboard layout
    │   ├── app.js                     # Canvas map renderer, touch/mouse events
    │   └── style.css                  # Modern dark-mode styling
    └── tools/                         # Self-tests and calibration scripts
        ├── encoder_test_v2.py         # Measure ticks/rev & verify sign (+1/-1)
        ├── calibrate_motors_v2.py     # Measure min_duty & top speed (max_tps)
        ├── selftest_base_v2.py        # Offline kinematics test (14/14 checks)
        ├── selftest_web_v2.py         # Web endpoints test (22/22 checks)
        └── selftest_nav_v2.py         # Nav2 parameter patch test
```

---

## 🚀 Quickstart & Setup on Raspberry Pi 4

### 1. Install Prerequisites
Run on the Raspberry Pi 4 (Ubuntu 22.04 LTS / ROS 2 Humble):
```bash
sudo apt update
sudo apt install -y python3-serial python3-pil python3-yaml \
    ros-humble-slam-toolbox ros-humble-nav2-bringup ros-humble-navigation2
```

### 2. Clone and Build
```bash
mkdir -p ~/ws/src
cd ~/ws/src
git clone https://github.com/ameyakulkarni-dor/amrilv1.git amr_pi_v2

cd ~/ws
colcon build --packages-select amr_base_v2 --symlink-install
source install/setup.bash
```

### 3. Flash ESP32 Firmware
1. Open `esp32_l298n_enc_v2/esp32_l298n_enc_v2.ino` in the Arduino IDE.
2. Select Board: **ESP32 Dev Module**.
3. Flash over USB. The serial monitor at `115200` baud will stream:
   ```text
   READY
   E,0,0,1024,0,0
   ```

---

## 🎮 Operating Guide

### Mode 1: SLAM Mapping & Exploration
Launch the complete stack in mapping mode:
```bash
ros2 launch amr_base_v2 mapping_v2.launch.py esp_port:=/dev/ttyUSB1
```
1. Open `http://<raspberry_pi_ip>:8080` or `http://amril.local:8080` in your web browser.
2. Switch to the **Mapping** tab.
3. Hold the on-screen **D-Pad** buttons (**FWD**, **LEFT**, **RIGHT**, **REV**) to drive the rover through the room.
4. Watch the map build live on the canvas.
5. When complete, enter a map name (e.g. `staffroom`) and click **💾 Save Map**. The map saves to `~/maps/staffroom.yaml` and `.pgm`.

---

### Mode 2: Autonomous Navigation
Launch Nav2 with your saved map:
```bash
ros2 launch amr_base_v2 navigation_v2.launch.py map_name:=staffroom esp_port:=/dev/ttyUSB1
```
1. Open `http://amril.local:8080`.
2. **Localize**: Click **Set Start**, then drag an arrow on the canvas matching the robot's physical position and heading to align AMCL.
3. **Save Desks / Stations**: Drive to a desk, enter a name (e.g., *Desk 1*), and click **Save Current Pose**.
4. **Navigate**: Tap **Go** next to any saved place, or drag an arrow anywhere on the map to dispatch a target heading.

---

### Mode 3: Multi-Station Document Delivery
1. Under **Delivery Workflow**, select **Station A (Pickup Desk)** and **Station B (Drop-off Desk)**.
2. Click **Start Delivery**.
3. Rover autonomously navigates to Station A.
4. Once arrived, the UI displays a green button: **Confirm Pickup**.
5. Once documents are placed on the rover, tap the button to dispatch the rover to Station B.

---

## 🛠️ Calibration & Diagnostics Tools

All tools run standalone on the Pi:

```bash
cd ~/ws/src/amr_pi_v2/amr_base_v2

# 1. Verify encoder ticks per revolution and direction signs (+1 / -1)
python3 tools/encoder_test_v2.py --port /dev/ttyUSB1 --revs 10

# 2. Measure motor deadband (min_duty) and top speed (max_tps)
python3 tools/calibrate_motors_v2.py --port /dev/ttyUSB1

# 3. Offline unit tests (run anytime without hardware attached)
python3 tools/selftest_base_v2.py
python3 tools/selftest_web_v2.py
python3 tools/selftest_nav_v2.py
```

---

## ⚙️ Key Configuration Parameters (`config/base_v2.yaml`)

```yaml
base_driver_v2:
  ros__parameters:
    port: /dev/ttyUSB1         # Serial port for ESP32
    baud: 115200

    wheel_diameter: 0.100      # 100 mm wheels
    track: 0.20                # 200 mm between wheel contact patches
    ticks_per_rev: 1000.0      # Measured encoder counts per revolution
    max_tps: 1600.0            # Ticks/sec at 100% duty (100 RPM motor)
    min_duty: 0.45             # 45% starting duty cycle to break gearbox friction

    open_loop: true            # Direct feedforward duty mode (prevents stall lockouts)
    cmd_timeout: 0.4           # 400 ms safety watchdog
    send_hz: 20.0              # 20 Hz command rate
```

---

## 📄 License
Open source and educational robotics project. Free for school, university, and community robotics use.

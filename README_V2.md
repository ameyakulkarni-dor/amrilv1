# AMR Rover Version 2 (V2) - Autonomous Mobile Robot

Autonomous mobile robot for school staff room file delivery, powered by **ROS 2 Humble**, **Raspberry Pi 4 (8 GB)**, **ESP32**, **L298N**, **Johnson 100 RPM DC gear motors with quadrature encoders (100 mm wheels)**, and **YDLIDAR X2**.

---

## What is New in V2
- **Zero-clash V2 Namespace**: Every file, node, config, and script uses a new `_v2` identifier so V1 remains completely untouched and testable in parallel.
- **Web Mission Control Dashboard**: Browser-based responsive UI accessible from any phone, tablet, or laptop on the local Wi-Fi (`http://<robot-ip>:8080`).
- **Interactive Map Canvas**: Tap & drag goal headings (`NavigateToPose`), live costmaps/grid, planned path visualizer, and live distance remaining.
- **Always-Visible Emergency Stop**: Instant motor cutoff and action cancellation from any view.
- **Per-Map Named Places & Home Station**: Save, list, go to named desks (e.g. "Teacher Desk 1", "Principal Office"), with a dedicated "Return Home" button.
- **Where am I? / Set Start Position**: Easily set AMCL initial pose (`/initialpose`) directly from the web canvas without RViz.
- **Area Navigation**: Draw a rectangle area on the map to automatically navigate to the safest free spot or patrol perimeter waypoints.
- **Delivery Mode**: Multi-step file transit between desks (Go to Station A &rarr; Wait for teacher file loading confirmation &rarr; Go to Station B).
- **Hardware Safety Hook for ToF Sensor**: ESP32 firmware includes a dedicated pin hook (`GPIO23`) that cuts PWM duty cycles directly in hardware if an obstacle is detected.
- **Updated Kinematics**: Tuned defaults for **100 mm diameter $\times$ 40 mm wide wheels** ($D = 0.100\text{ m}$).

---

## Hardware Profile & Wiring

| Component | Function | Pins / Connection |
| :--- | :--- | :--- |
| **Raspberry Pi 4 (8GB)** | Host (Ubuntu 22.04, ROS 2 Humble) | Powers ESP32 over USB serial (`115200` baud). YDLIDAR X2 connected to USB3 port. |
| **ESP32 Microcontroller** | Low-level motor PID, encoders, safety | Powered via Pi USB serial (`/dev/serial/by-path/...`). |
| **L298N Driver (Left)** | Left Johnson motor drive | ENA: `GPIO 25` (PWM), IN1: `GPIO 26`, IN2: `GPIO 27` (Jumpers removed). |
| **L298N Driver (Right)**| Right Johnson motor drive | ENB: `GPIO 13` (PWM), IN3: `GPIO 14`, IN4: `GPIO 12` (Jumpers removed). |
| **Left Encoder** | Left wheel quadrature feedback | Phase A: `GPIO 34`, Phase B: `GPIO 35`, VCC: ESP32 `3.3V`, GND: Common. |
| **Right Encoder** | Right wheel quadrature feedback | Phase A: `GPIO 32`, Phase B: `GPIO 33`, VCC: ESP32 `3.3V`, GND: Common. |
| **ToF Obstacle Hook** | Future forward proximity cutoff | Sensor OUT: `GPIO23` (active-LOW trigger, internal pull-up). |
| **YDLIDAR X2** | 2D LiDAR 360° laser scanner | USB adapter data cable to Pi USB3 port; auxiliary 5V USB power connected. |
| **Battery & Power** | Motor 12V supply | 12V battery to L298N 12V terminal; all grounds common (Battery (-), L298N GND, ESP32 GND). |

---

## Directory Structure
```
amr_project_v2/
├── README_V2.md
├── CHECKLIST_V2.md
├── CHANGES_V1_TO_V2.md
├── esp32_l298n_enc_v2/
│   └── esp32_l298n_enc_v2.ino
└── amr_base_v2/
    ├── package.xml
    ├── setup.py
    ├── setup.cfg
    ├── resource/amr_base_v2
    ├── amr_base_v2/
    │   ├── __init__.py
    │   ├── base_core_v2.py
    │   ├── base_driver_v2.py
    │   ├── dashboard_node_v2.py
    │   ├── map_coords_v2.py
    │   ├── nav2_patch_v2.py
    │   └── place_store_v2.py
    ├── config/
    │   ├── base_v2.yaml
    │   ├── nav2_overrides_v2.yaml
    │   ├── slam_toolbox_v2.yaml
    │   ├── slam_toolbox_handheld_v2.yaml
    │   └── ydlidar_x2_v2.yaml
    ├── launch/
    │   ├── base_v2.launch.py
    │   ├── lidar_v2.launch.py
    │   ├── dashboard_v2.launch.py
    │   ├── mapping_v2.launch.py
    │   ├── mapping_handheld_v2.launch.py
    │   └── navigation_v2.launch.py
    ├── web/
    │   ├── index.html
    │   ├── style.css
    │   └── app.js
    └── tools/
        ├── selftest_base_v2.py
        ├── selftest_web_v2.py
        ├── selftest_nav_v2.py
        ├── encoder_test_v2.py
        └── calibrate_motors_v2.py
```

---

## Installation & Setup on Raspberry Pi 4

### 1. Install System Dependencies
Open a terminal on your Pi 4 (Ubuntu 22.04):
```bash
sudo apt update
sudo apt install -y python3-serial python3-pil python3-yaml \
    ros-humble-slam-toolbox ros-humble-nav2-bringup ros-humble-navigation2
```

### 2. Identify Serial Ports
Because both the ESP32 and the YDLIDAR X2 use USB-to-serial chips, address them by their physical USB socket paths to ensure persistent ports:
```bash
ls -l /dev/serial/by-path/
```
Update `config/base_v2.yaml` (ESP32 port) and `config/ydlidar_x2_v2.yaml` (LiDAR port) with the full `/dev/serial/by-path/...` strings.

### 3. Build the V2 ROS 2 Package
In your ROS 2 workspace (e.g. `~/ros2_ws`):
```bash
mkdir -p ~/ros2_ws/src
cp -r /path/to/amr_base_v2 ~/ros2_ws/src/
cd ~/ros2_ws
colcon build --symlink-install --packages-select amr_base_v2
source install/setup.bash
```

---

## Step-by-Step Run Order

### Step 0: Flash ESP32 Firmware
1. Open Arduino IDE or VS Code with ESP32 board support.
2. Select Board: **ESP32 Dev Module**.
3. Open `esp32_l298n_enc_v2/esp32_l298n_enc_v2.ino`.
4. Upload to the ESP32 over USB.
5. In Serial Monitor (`115200` baud), you should see `READY` followed by 50 Hz telemetry lines:
   ```
   E,0,0,1024,0,0
   ```

### Step 1: Offline Unit Tests (Zero Hardware Needed)
Verify math, kinematics, area algorithms, and parameter merging:
```bash
python3 tools/selftest_base_v2.py
python3 tools/selftest_web_v2.py
python3 tools/selftest_nav_v2.py
```
All tests must report **PASSED**.

### Step 2: Calibrate Wheels & Motors on Physical Robot
1. **Encoder Count & Direction**:
   ```bash
   python3 tools/encoder_test_v2.py --port /dev/ttyUSB0 --revs 10
   ```
   Mark tyre at the floor, turn wheel forward 10 full revolutions. Verify counts are positive (`enc_sign = 1`) and note measured `ticks_per_rev`.
2. **Motor Duty Calibration**:
   ```bash
   python3 tools/calibrate_motors_v2.py --port /dev/ttyUSB0
   ```
   Measures `min_duty` and `max_tps`. Update `config/base_v2.yaml` with the measured values.

### Step 3: Run SLAM Mapping Mode
Launch the mapping stack (Base + LiDAR + SLAM Toolbox + Web Mission Control):
```bash
ros2 launch amr_base_v2 mapping_v2.launch.py map_name:=staffroom
```
*(Or for hand-carried mapping without wheel motors: `ros2 launch amr_base_v2 mapping_handheld_v2.launch.py`)*

1. Open your browser on your phone or laptop (connected to the same Wi-Fi as the Pi):
   ```
   http://<raspberry_pi_ip>:8080
   ```
2. Switch to **Mapping** mode on the top toolbar.
3. Use the on-screen **D-Pad** (FWD, LEFT, RIGHT, REV) to drive the rover smoothly around the staff room (dead-man watchdog automatically stops rover on button release).
4. Watch the map build live on the HTML5 canvas.
5. Once the whole area is covered, type a map name (e.g. `staffroom`) and click **Save Map**. The map is saved as `~/maps/staffroom.yaml` and `~/maps/staffroom.pgm`.

### Step 4: Run Autonomous Navigation Mode
Launch Nav2 with the saved map:
```bash
ros2 launch amr_base_v2 navigation_v2.launch.py map:=~/maps/staffroom.yaml
```

1. Open `http://<raspberry_pi_ip>:8080`.
2. **Localise Initial Position**:
   - If the robot's position on the map does not match physical reality, click **Set Start**.
   - Tap and drag an arrow on the canvas matching the robot's real position and facing direction. AMCL will snap laser scans to the walls.
3. **Save Named Places (Staff Room Desks)**:
   - Drive or place rover at a desk. Under **Save Current Robot Pose as Place**, enter a name (e.g. `Desk 1`, `Desk 2`, `Printer`, `Staff Room Entry`).
   - For your charging/start station, check **Set as Default Home Station**.
4. **Autonomous Navigation**:
   - Tap **Go** next to any saved place in the list, OR tap and drag an arrow anywhere on the map to send a goal heading.
   - The green planned path line and remaining distance will update live as the rover navigates.
   - To stop at any moment, hit the big red **EMERGENCY STOP** button.

### Step 5: Area Navigation & Delivery Workflow
- **Area Rectangle**:
  1. Click **Select Area** and drag a rectangle over a zone on the map.
  2. Choose **Best Free Spot** (moves to the most obstacle-free clearance point) or **Loop Perimeter** (patrols the perimeter corners).
- **File Delivery Mode**:
  1. Under **Delivery Workflow**, select **Station A (Pickup Desk)** and **Station B (Dropoff Desk)**.
  2. Click **Start Delivery**.
  3. Rover navigates to Station A and stops.
  4. The web UI displays a glowing green button: **Files Loaded: Send to Station B**.
  5. Once the teacher loads the file folder, they tap the button. The rover autonomously navigates to Station B and reports delivery complete!

---

## Future ToF Obstacle Sensor Integration
The ESP32 firmware already has the hook implemented:
1. Connect a digital ToF sensor (such as VL53L0X/VL53L1X board with active-low interrupt OUT, or digital proximity switch) to **ESP32 GPIO 23**.
2. In `esp32_l298n_enc_v2.ino`, set:
   ```cpp
   #define TOF_SENSOR_ENABLED 1
   ```
3. When the ToF sensor detects an obstacle closer than its threshold, the ESP32 hardware interrupt cuts motor PWM to 0 immediately, sets the latched safety flag, and streams `tof_stop = 1` to ROS 2 (`/tof_obstacle` topic and web UI badge).

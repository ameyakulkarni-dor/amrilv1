# AMR Rover V2 - Hardware Testing & Verification Checklist

This checklist clearly delineates what has been **verified by automated tests / simulation** versus what is **untested on physical hardware** and must be verified on the physical robot.

---

## 1. Current Testing Status Matrix

| Subsystem / Feature | Offline / PC Status | Physical Robot Hardware Status |
| :--- | :---: | :---: |
| **YDLIDAR X2 USB & Scan** | Verified (`/scan` at ~11.5 Hz in RViz) | **TESTED & VERIFIED** (from V1) |
| **L298N Motor Bench Test** | Verified open-loop spin | **TESTED & VERIFIED** (from V1) |
| **ESP32 V2 Firmware Logic** | Passed (`tools/selftest_base_v2.py`) | **UNTESTED ON HARDWARE** |
| **Quadrature Encoders (Johnson Motors)** | Simulated at 50 Hz | **UNTESTED ON HARDWARE** |
| **100mm Wheels Odometry Integration** | Passed analytic straight, arc, spin tests | **UNTESTED ON HARDWARE** |
| **ToF Hardware Proximity Cutoff Hook** | Logic tested (`GPIO23` cut simulation) | **UNTESTED ON HARDWARE** |
| **SLAM Toolbox Online Mapping** | Config verified against Humble schema | **UNTESTED ON HARDWARE** |
| **Web Mission Control UI (Phone/Laptop)** | API & Canvas verified (`selftest_web_v2.py`) | **UNTESTED ON HARDWARE** |
| **Map Saving via Web UI** | Command pipeline verified | **UNTESTED ON HARDWARE** |
| **Nav2 Autonomous Navigation & Overrides**| Parameter tree merge verified | **UNTESTED ON HARDWARE** |
| **AMCL Localisation & Start Pose** | `/initialpose` dispatch verified | **UNTESTED ON HARDWARE** |
| **Per-Map Named Places & Home** | Passed YAML load/save/delete tests | **UNTESTED ON HARDWARE** |
| **Area Best Free Spot & Perimeter Loop** | Algorithm verified on synthetic grids | **UNTESTED ON HARDWARE** |
| **Delivery Workflow State Machine** | Tested state transitions (`IDLE` to `COMPLETE`)| **UNTESTED ON HARDWARE** |

---

## 2. Step-by-Step Hardware Verification Checklist

Follow these steps sequentially on the real rover to safely bring up the system.

### Phase A: Bench Test (Wheels Off Ground)
> [!CAUTION]
> Prop the rover chassis up on a stand or block so both drive wheels can spin freely in the air. Keep battery disconnected until encoder test is done.

- [ ] **A.1 Firmware Flash**:
  Flash `esp32_l298n_enc_v2.ino`. Open Arduino Serial Monitor (`115200` baud).
  - *Pass criteria*: Rover prints `READY` and streams `E,0,0,<ms>,0,0` at 50 Hz.
- [ ] **A.2 Encoder Counts & Sign Test**:
  Run `python3 tools/encoder_test_v2.py --port /dev/ttyUSB0 --revs 10`.
  - Turn left wheel forward 10 full turns by hand: Check if raw count is positive.
  - Turn right wheel forward 10 full turns by hand: Check if raw count is positive.
  - *Pass criteria*: Both counts increase when turned forward. If either is negative, set `enc_sign_left: -1` or `enc_sign_right: -1` in `config/base_v2.yaml`. Record average `ticks_per_rev`.
- [ ] **A.3 Motor Power & Direction (Connect 12V Battery)**:
  Run `python3 tools/calibrate_motors_v2.py --port /dev/ttyUSB0`.
  - *Pass criteria*: When duty is applied forward, wheels spin forward. Both motors spin smoothly without jitter. Note recommended `min_duty` and `max_tps` and write them into `config/base_v2.yaml`.
- [ ] **A.4 Stall Fault Safety Test**:
  Hold a wheel lightly with a gloved hand while commanding low duty.
  - *Pass criteria*: After ~1.5 seconds of stalled duty $\ge 0.9$, the ESP32 latches fault flag (`fault = 1`), cuts motor PWM to 0, and ceases driving until `/clear_fault` or `/api/stop` is issued.
- [ ] **A.5 Watchdog Test**:
  Unplug USB cable or pause Python process while wheels are turning.
  - *Pass criteria*: Motors must stop moving within 400 ms.

---

### Phase B: Ground Odometry Calibration (Floor Test)
Place the rover on a flat, smooth staff room floor.

- [ ] **B.1 Straight Line 2-Metre Roll**:
  Mark starting wheel contact on floor with masking tape. Drive forward exactly 2.0 metres using:
  ```bash
  ros2 launch amr_base_v2 base_v2.launch.py
  ```
  Monitor `/odom` via `ros2 topic echo /odom`.
  - Measure physical distance traveled with a tape measure.
  - *Pass criteria*: Odometry `pose.pose.position.x` matches tape measure within $\pm 2\text{ cm}$. If inaccurate, tune `wheel_diameter` in `config/base_v2.yaml`.
- [ ] **B.2 360° In-Place Rotation**:
  Command 1 full in-place turn:
  ```bash
  ros2 topic pub /cmd_vel geometry_msgs/msg/Twist "{angular: {z: 0.5}}" -r 20
  ```
  - Measure physical rotation.
  - *Pass criteria*: Rover stops exactly at its initial orientation when `/odom` yaw reaches $2\pi$ ($360^\circ$). If under-turning or over-turning, adjust `track` (wheel-to-wheel distance) in `config/base_v2.yaml`.

---

### Phase C: LiDAR & SLAM Mapping Test
- [ ] **C.1 LiDAR Static Frame**:
  Launch `ros2 launch amr_base_v2 lidar_v2.launch.py`.
  - In RViz or web dashboard, confirm laser points form crisp outlines of surrounding walls without skew.
- [ ] **C.2 Mapping Stack Launch**:
  Launch `ros2 launch amr_base_v2 mapping_v2.launch.py map_name:=staffroom`.
- [ ] **C.3 Web Dashboard Connection**:
  From a phone connected to the rover's Wi-Fi, open `http://<raspberry_pi_ip>:8080`.
  - *Pass criteria*: Header shows `CONNECTED` badge, map canvas shows live expanding grid, D-pad is responsive.
- [ ] **C.4 Dead-Man D-Pad Driving**:
  Press and hold `FWD` button on phone screen: rover moves forward at $\le 0.15\text{ m/s}$. Release button: rover stops immediately.
- [ ] **C.5 Map Save Test**:
  After mapping room, enter `staffroom` in the Save Map box and tap **Save Map**.
  - *Pass criteria*: Check that `~/maps/staffroom.yaml` and `~/maps/staffroom.pgm` exist and contain a complete room outline.

---

### Phase D: Nav2 Autonomous Navigation & Delivery Test
- [ ] **D.1 Bringup Navigation**:
  Launch:
  ```bash
  ros2 launch amr_base_v2 navigation_v2.launch.py map:=~/maps/staffroom.yaml
  ```
- [ ] **D.2 Initial Pose Alignment**:
  In web UI, click **Set Start**, then tap & drag arrow on canvas where robot is physically situated.
  - *Pass criteria*: Laser scan points align immediately with the wall outlines on the map.
- [ ] **D.3 Tap-to-Navigate Point Goal**:
  With tool set to **Set Goal**, tap an open corridor spot and drag heading arrow.
  - *Pass criteria*: Green planned path line appears on canvas, rover navigates smoothly to the spot, slows down, and stops within 10 cm of goal with correct heading.
- [ ] **D.4 Emergency Stop Verification**:
  While rover is driving along a path, tap the red **EMERGENCY STOP** button.
  - *Pass criteria*: Rover comes to an immediate halt; Nav2 goal is canceled.
- [ ] **D.5 Named Places & Home**:
  Drive rover to Desk 1. Enter `Desk 1` and save. Drive to Desk 2, enter `Desk 2` and save. Save Home station with **Set as Default Home Station**.
  - Tap **Go to Home**: Rover plans path and drives autonomously to Home.
- [ ] **D.6 Area Navigation**:
  Draw a rectangle over an open zone on the canvas. Tap **Best Free Spot**.
  - *Pass criteria*: Rover finds the point furthest from obstacle walls inside the rectangle and navigates there.
- [ ] **D.7 File Delivery Workflow**:
  Select `Station A: Desk 1`, `Station B: Desk 2`. Click **Start Delivery**.
  - *Pass criteria*:
    1. Rover drives to Desk 1 and stops.
    2. Phone UI displays **Files Loaded: Send to Station B**.
    3. Teacher places file folder on top and taps the confirm button.
    4. Rover departs Desk 1, drives to Desk 2, and reports arrival.

---

### Phase E: Future ToF Sensor Safety Verification (When Installed)
- [ ] Connect sensor output to ESP32 `GPIO23`. Enable `#define TOF_SENSOR_ENABLED 1`.
- [ ] Walk directly in front of the rover while it is navigating.
- [ ] *Pass criteria*: Motors cut out instantly at hardware level; web dashboard displays flashing red `TOF STOP` badge.

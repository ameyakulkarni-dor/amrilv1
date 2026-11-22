# Summary of Changes: Version 1 (V1) &rarr; Version 2 (V2)

This document provides a concise record of architectural and functional enhancements implemented in **Version 2 (V2)**, along with the engineering rationale behind each change.

---

## 1. High-Level Comparison Matrix

| Component / Feature | Version 1 (V1) | Version 2 (V2) | Rationale |
| :--- | :--- | :--- | :--- |
| **Package & File Names** | `amr_base` (`base_driver.py`, etc.) | `amr_base_v2` (`base_driver_v2.py`, etc.) | **Strict zero-clash isolation**: Allows independent testing without overwriting V1 reference code. |
| **Operator Interface** | Tkinter GUI (`place_picker.py`) | Web Mission Control (`HTML5 Canvas + JS`) | Accessible from any teacher's smartphone, tablet, or laptop on Wi-Fi without needing an HDMI display or X11 forwarding. |
| **Manual Driving / Teleop** | Keyboard teleop / CLI | On-screen touch D-pad with dead-man watchdog | Safe mapping; releasing the touch button immediately halts motion; backend enforces 400ms timeout and strict $\le 0.15\text{ m/s}$ speed limit. |
| **Goal Pose Setting** | RViz2 2D Goal Pose tool or CLI | Tap & drag heading arrow on Web Canvas | Visual heading orientation directly on the phone screen without installing desktop ROS tools. |
| **Emergency Stop** | Terminal `Ctrl+C` | Persistent, high-priority red STOP button | Instant motor cutoff and Nav2 action cancellation available from every view. |
| **Named Places Management** | Global `places.yaml` | Per-map `places_<map_name>.yaml` + Home flag | Prevents place collisions across different rooms/maps; dedicated "Go Home" shortcut. |
| **Robot Initial Pose (AMCL)** | RViz2 "2D Pose Estimate" | Web canvas "Set Start" tool | Allows teachers to set the robot's starting location (`/initialpose`) directly on the map from their phone. |
| **Area Navigation** | None | Bounding rectangle: Best Free Spot & Perimeter Loop | Directs the rover to an open room zone or patrols around an area. |
| **File Delivery Workflow** | Manual one-by-one goals | Automated A &rarr; Wait &rarr; B delivery state machine | Purpose-built for staff room file delivery between teachers' desks. |
| **Wheel Diameter Default** | `0.065 m` (65 mm) | `0.100 m` (100 mm Johnson motor wheels) | Accurately models the physical hardware geometry ($100\text{ mm} \times 40\text{ mm}$ wheels). |
| **Obstacle Sensor Safety** | Software LiDAR costmap only | ESP32 hardware ToF cutoff hook (`GPIO23`) | Fast hardware safety cutoff for low-profile obstacles under the LiDAR laser plane. |
| **Backend Footprint** | Multiple nodes | Single combined node (`dashboard_node_v2.py`) | Minimizes CPU, RAM, and context switching overhead on the Raspberry Pi 4. |
| **ESP32 Pinout** | Left enc 16/17, Right enc 4/13, ENB 32, IN3 18, IN4 19 | Left enc 34/35, Right enc 32/33, ENB 13, IN3 14, IN4 12 | Updated pin assignments for physical ESP32 wiring cleanly separating PWM and Hall interrupts. |

---

## 2. Detailed Technical Breakdown

### A. Zero-Clash V2 Namespacing
- **Firmware**: Renamed from `esp32_l298n_enc.ino` to `esp32_l298n_enc_v2.ino`.
- **ROS 2 Package**: `amr_base_v2` with nodes `base_driver_v2` and `dashboard_node_v2`.
- **Configs**: `base_v2.yaml`, `nav2_overrides_v2.yaml`, `slam_toolbox_v2.yaml`, `slam_toolbox_handheld_v2.yaml`, `ydlidar_x2_v2.yaml`.
- **Launchers**: `base_v2.launch.py`, `lidar_v2.launch.py`, `mapping_v2.launch.py`, `mapping_handheld_v2.launch.py`, `navigation_v2.launch.py`, `dashboard_v2.launch.py`.
- **Tools**: `selftest_base_v2.py`, `selftest_web_v2.py`, `selftest_nav_v2.py`, `encoder_test_v2.py`, `calibrate_motors_v2.py`.

### B. Lightweight Web Mission Control
- Built with vanilla modern JavaScript and HTML5 Canvas.
- Zero NPM, Webpack, or Node.js runtime required on the Pi 4.
- Served directly by Python standard library's `ThreadingHTTPServer` embedded in `dashboard_node_v2`.
- Emits base64 PNG/BMP maps directly from `/map` OccupancyGrid messages.
- Sub-pixel continuous coordinate transformations isolated in `map_coords_v2.py`.

### C. Safety Architecture
1. **Double Watchdog**:
   - Firmware level: 400 ms timeout without valid `V` command immediately cuts motor duty to zero.
   - Web node level: 400 ms timeout on manual `/api/drive` commands immediately stops velocity publishing.
2. **Motor Stall Detection**:
   - Firmly latched if motor duty is $\ge 0.9$ for $>1.5\text{ s}$ without encoder movement.
3. **Strict Speed Clamping**:
   - Mapping mode manual drive is capped in backend at $0.15\text{ m/s}$ and $0.6\text{ rad/s}$.
4. **ToF Hardware Proximity Cutoff**:
   - `GPIO23` acts as a fast-acting hardware interrupt. When triggered, motor PWM duty is zeroed immediately without waiting for ROS 2 network latencies.

### D. Multi-Station Delivery State Machine
- Manages the entire delivery sequence:
  $$\text{IDLE} \longrightarrow \text{GOING\_A} \longrightarrow \text{WAITING\_A} \longrightarrow \text{GOING\_B} \longrightarrow \text{COMPLETE}$$
- Once at Station A, displays a clear confirmation button on the web interface. Rover remains stationary until teacher taps **Files Loaded: Send to Station B**.

### E. Area Path Algorithms
- `find_best_free_spot()`: Scans the user-drawn rectangle, identifies all free cells, and evaluates obstacle clearance using Euclidean distance transforms to select the safest parking location.
- `generate_perimeter_waypoints()`: Computes an inward-buffered rectangular patrol loop with oriented headings.

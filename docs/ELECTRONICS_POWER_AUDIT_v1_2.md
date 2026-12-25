# AMRIL v1.2 — Electronics, Power & Thermal Audit

Practical, lightweight electrical and thermal guardrails for the AMRIL rover (Raspberry Pi 4 8GB, ESP32 DevKit V1, L298N dual H-bridge, 2× Johnson 12V 100 RPM gearmotors with quadrature encoders, YDLIDAR X2, 12V Li-ion pack + 5V/3A buck converter). Designed to prevent brownouts, USB drops, and thermal throttling **without** limiting robot speed or over-complicating the software stack.

---

## 1. Current-Spike & Brownout Prevention Checklist

Sudden motor starts or full-speed reversals draw locked-rotor inrush currents (~3–5 A total across two Johnson 12V motors), dipping the 12V bus and resetting the Pi 4 or dropping USB serial ports (`/dev/ttyUSB*`).

- [ ] **Bulk Capacitor on L298N 12V Rail:** Solder or clamp a **1000 µF–2200 µF, ≥ 25V low-ESR electrolytic capacitor** (plus an optional **0.1 µF ceramic** cap) directly across the L298N `12V` and `GND` screw terminals. This absorbs PWM switching noise and brief inrush transients locally.
- [ ] **Dedicated Pi 4 Power Branch (Star Topology):** Wire the **5V/3A (or 5V/5A) buck converter** directly to the 12V battery distribution block/switch using short 16–18 AWG wires—**never** daisy-chain the buck converter off the L298N screw terminals or use the L298N onboard 5V regulator for the Pi.
- [ ] **Common Ground:** Keep a single low-impedance ground tie between battery GND, L298N GND, buck GND, and ESP32 GND so encoder signals and USB serial don't float during motor transients.
- [ ] **Firmware Soft-Start & Reversal Dead-Time (`esp32_l298n_enc_v1_2.ino`):**
  - Acceleration slew rate: `3.0` duty/s (0 → 100% in ~333 ms) — snappy acceleration, full top speed preserved, eliminates step-inrush spikes.
  - Deceleration slew rate: `6.0` duty/s (100% → 0 in ~167 ms).
  - Reversal dead-time: `50 ms` zero-crossing coast pause before flipping H-bridge polarity, preventing L298N shoot-through and back-EMF surges.
- [ ] **Pi Under-Voltage Verification:** After driving and reversing the rover, run on the Pi:
  ```bash
  vcgencmd get_throttled
  ```
  Expected output: `throttled=0x0`. If bit `0x1` or `0x10000` is set, the 5V rail sagged below 4.63V (check buck wiring, add bulk cap on 12V, or upgrade to a 5V/5A buck).

---

## 2. Raspberry Pi 4 Thermal & CPU Budget (SLAM + Nav2)

The Pi 4 (8GB) begins soft thermal throttling at **80 °C** and hard throttling at **85 °C**. Under simultaneous `slam_toolbox` + `Nav2` + `ydlidar_ros2_driver` + web dashboard, unthrottled SLAM map rasterization can saturate 2–3 cores and cause scan drops or sluggish TF.

### Hardware Cooling
- Use aluminum heatsinks + a **5V cooling fan** (powered from the 5V buck output, not the ESP32) to hold sustained CPU temperatures under **65–70 °C**.
- Quick live health check:
  ```bash
  vcgencmd measure_temp && vcgencmd get_throttled
  ```

### Lightweight Software CPU Budget (No Speed Penalty)
| Subsystem | Recommended Setting | Why |
| :--- | :--- | :--- |
| `slam_toolbox` | `map_update_interval: 1.0`–`1.5` s | Re-rasterizing `/map` at 0.5 s burns heavy CPU with little visual gain; 1.0–1.5 s keeps maps crisp and responsive. |
| `slam_toolbox` | `transform_publish_period: 0.05` (20 Hz) | 20 Hz `map->odom` TF is plenty for Nav2 and halves TF overhead vs. 50 Hz. |
| `slam_toolbox` | `minimum_travel_distance: 0.10` m, `minimum_travel_heading: 0.10` rad | Prevents redundant Ceres optimizations while the rover is stationary or barely creeping. |
| `slam_toolbox` | `throttle_scans: 1` (YDLIDAR X2 ~5–8 Hz) | X2 scan rate is already low; keep all scans so map quality stays high. |
| `base_driver_v1_2` | 20 Hz serial command / 50 Hz `/odom` & TF | Lightweight (< 3% CPU) and keeps TF buffer fresh for LiDAR scan matching. |
| Web Dashboard | Cache rendered map PNG by `map_version` | Avoids re-encoding occupancy grid images when `/map` hasn't changed. |

---

## 3. Safe Serial Command & Hardware E-STOP Contract (v1.2)

Firmware `esp32_l298n_enc_v1_2.ino` uses **115200 baud, newline-terminated (`\n`)** ASCII commands and preserves the exact v2 pinout (`ENA=25, IN1=26, IN2=27, ENB=13, IN3=14, IN4=12, L_ENC=34/35, R_ENC=32/33, ToF=23`).

| Command | Format | Behavior |
| :--- | :--- | :--- |
| **Instant E-STOP** | `S\n` | **Bypasses soft-start ramp.** Immediately sets `IN1..IN4 = LOW`, `PWM = 0`, clears targets & PID integrators, and holds motors off until a new valid `V`, `D`, or `C` command arrives. |
| **Open-Loop Duty** | `D,<l>,<r>\n` | Sets left/right duty in `[-1.0, 1.0]` with soft-start ramp + 50 ms reversal dead-time. |
| **Closed-Loop Vel** | `V,<l>,<r>\n` | Sets left/right wheel speed in ticks/s with PID + soft-start ramp + stall fault detection. |
| **PID / Tuning** | `P,<kp>,<ki>,<kd>,<maxTps>,<minDuty>,<sL>,<sR>\n` | Updates runtime tuning parameters. |
| **Clear Fault** | `C\n` | Clears latched stall fault (`fault=1`) and E-STOP hold state. |
| **Boot / Telemetry** | `READY` / `E,<l>,<r>,<ms>,<fault>,<tof>` | Unchanged from v2 (50 Hz telemetry stream; safe read-only handshake signature for port auto-detection). |

### Operational Safety Notes
- **400 ms Watchdog:** If serial commands stop arriving for > 400 ms, ESP32 automatically ramps targets to 0.
- **L298N Thermal Limit:** L298N drops ~2–3 V across its BJT stages and is rated for ~2 A continuous per channel. Normal driving of the Johnson 12V 100 RPM motors is well within limits; avoid prolonged full-duty stalls against obstacles (use closed-loop mode `V` or ensure E-STOP / Nav2 recovery intervenes promptly).
- **USB Port Stability:** Use udev symlinks (`/dev/amril_esp32`, `/dev/amril_lidar`) and read-only handshake probing on reconnect so the ESP32 driver never writes bytes to the YDLIDAR X2.

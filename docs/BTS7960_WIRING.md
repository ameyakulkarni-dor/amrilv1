# AMRIL — Dual BTS7960 (IBT-2) High-Current MOSFET Motor Driver Wiring

> **Why upgrade from L298N to BTS7960?**
> The L298N drops **2.0V–2.5V** as heat and struggles with low-speed gearbox friction on 100 RPM Johnson motors. The **BTS7960 (IBT-2)** uses low-resistance MOSFETs (`< 0.2V` drop, up to **43A** per channel), delivering higher torque, cooler operation, longer battery life, and smooth low-speed control.
>
> **Important:** One BTS7960 module drives **one** DC motor. For AMRIL's differential drive, you need **two BTS7960 modules** (Left + Right).

---

## Visual Wiring Diagram

![AMRIL Dual BTS7960 Wiring Diagram](bts7960_wiring_diagram.png)

---

## 1. Power Distribution (12V High-Current Side)

| Source | Destination | Wire Gauge | Notes |
| :--- | :--- | :--- | :--- |
| **12V Battery (+)** | **20A Inline Fuse → Master Switch** | 14–16 AWG | Mandatory short-circuit protection |
| **Master Switch OUT** | **BTS7960 #1 `B+`**, **BTS7960 #2 `B+`**, **5V Buck `IN+`** | 14–16 AWG | High-current 12V distribution bus |
| **12V Battery (-)** | **BTS7960 #1 `B-`**, **BTS7960 #2 `B-`**, **5V Buck `IN-`**, **ESP32 `GND`** | 14–16 AWG | **All grounds must be common** |
| **BTS7960 #1 `M+ / M-`** | **Left Johnson Motor (+/-)** | 16 AWG | Swap `M+`/`M-` if wheel spins backward |
| **BTS7960 #2 `M+ / M-`** | **Right Johnson Motor (+/-)** | 16 AWG | Swap `M+`/`M-` if wheel spins backward |

---

## 2. Logic Control Wiring (ESP32 ↔ Dual BTS7960)

> **3.3V Logic Safety:** Power both BTS7960 `VCC` pins from **ESP32 `3.3V`** (not 5V). The IBT-2's `74HC244` input buffer operates cleanly at 3.3V, matching ESP32 GPIO voltage levels safely.

### Left Motor — BTS7960 #1
| BTS7960 Pin | Pin # | ESP32 Pin | Function |
| :--- | :---: | :--- | :--- |
| **RPWM** | 1 | `GPIO 25` | Forward PWM (LEDC Ch 0, 20 kHz) |
| **LPWM** | 2 | `GPIO 26` | Reverse PWM (LEDC Ch 1, 20 kHz) |
| **R_EN + L_EN** | 3 & 4 | `GPIO 27` | Tie `R_EN` & `L_EN` together → `GPIO 27` (HIGH = Enabled, LOW = Hardware Brake/Cutoff) |
| **R_IS / L_IS** | 5 & 6 | *NC* | Optional current sense alarm (leave disconnected) |
| **VCC** | 7 | `3.3V` | Logic power from ESP32 3.3V rail |
| **GND** | 8 | `GND` | Logic ground to ESP32 GND |

### Right Motor — BTS7960 #2
| BTS7960 Pin | Pin # | ESP32 Pin | Function |
| :--- | :---: | :--- | :--- |
| **RPWM** | 1 | `GPIO 13` | Forward PWM (LEDC Ch 2, 20 kHz) |
| **LPWM** | 2 | `GPIO 14` | Reverse PWM (LEDC Ch 3, 20 kHz) |
| **R_EN + L_EN** | 3 & 4 | `GPIO 4` | Tie `R_EN` & `L_EN` together → `GPIO 4` *(Avoid `GPIO 12` — ESP32 boot strapping pin!)* |
| **R_IS / L_IS** | 5 & 6 | *NC* | Optional current sense alarm (leave disconnected) |
| **VCC** | 7 | `3.3V` | Logic power from ESP32 3.3V rail |
| **GND** | 8 | `GND` | Logic ground to ESP32 GND |

---

## 3. Quadrature Encoders & Safety Hook (Unchanged from V2)

| Peripheral | Pin | ESP32 Pin | Notes |
| :--- | :--- | :--- | :--- |
| **Left Encoder** | Phase A / B | `GPIO 34` / `GPIO 35` | Add external **10 kΩ pull-up resistors** to `3.3V` (GPIO 34/35 have no internal pull-ups) |
| **Right Encoder** | Phase A / B | `GPIO 32` / `GPIO 33` | Internal pull-ups enabled in firmware |
| **Encoder Power** | VCC / GND | `3.3V` / `GND` | **3.3V ONLY** — never connect 5V to ESP32 GPIOs |
| **ToF Obstacle Sensor** | OUT | `GPIO 23` | Active-LOW hardware cutoff hook |

---

## 4. Firmware Control Note (L298N vs BTS7960)

Unlike L298N (`ENA` + `IN1/IN2`), BTS7960 uses **dual-PWM** (`RPWM` for forward, `LPWM` for reverse):
- **Forward**: `RPWM = duty (0..255)`, `LPWM = 0`
- **Reverse**: `RPWM = 0`, `LPWM = duty (0..255)`
- **Stop / Coast**: `RPWM = 0`, `LPWM = 0` (and pull `R_EN/L_EN` LOW on E-Stop or ToF fault)
- **Recommended PWM Frequency**: `15–20 kHz` (silent operation, well within BTS7960's 25 kHz rating)
- **Updated `config/base_v2.yaml` Starting Duty**: You can lower `min_duty` from `0.45` down to `~0.18–0.22` thanks to the near-zero MOSFET voltage drop!

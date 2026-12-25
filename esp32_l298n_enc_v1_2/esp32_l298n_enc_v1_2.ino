// ============================================================================
// esp32_l298n_enc_v1_2.ino — Version 1.2 Firmware for AMRIL Rover
// ============================================================================
// Based on esp32_l298n_enc_v2.ino with practical electrical safety upgrades:
//   - Smooth PWM slew-rate limiting (soft-start ramp) to curb 12V inrush
//     spikes and prevent Raspberry Pi 4 / ESP32 brownouts without limiting
//     top speed.
//   - 50 ms direction-reversal dead-time (zero-crossing coast pause) to
//     prevent L298N H-bridge shoot-through and current surges.
//   - Instant hardware E-STOP command ('S\n') that BYPASSES the ramp, cuts
//     PWM to 0 immediately, clears targets/integrators, and holds motors off
//     until a new valid command arrives.
//   - Preserves exact v2 pinout, 'READY' boot banner, 50 Hz telemetry
//     ('E,<l>,<r>,<ms>,<fault>,<tof>'), PID, ToF hook, and 400 ms watchdog.
//
// CONNECTIONS (Verified Pinout — Unchanged from v2):
//   L298N Driver:
//     Left Motor:   ENA=GPIO 25 (PWM), IN1=GPIO 26, IN2=GPIO 27
//     Right Motor:  ENB=GPIO 13 (PWM), IN3=GPIO 14, IN4=GPIO 12
//     Jumpers removed on ENA/ENB; 12V battery to L298N 12V; common grounds.
//   Quadrature Encoders:
//     VCC:          ESP32 3.3V (Safe logic power for Hall sensors)
//     GND:          ESP32 GND (Shared ground)
//     Left Wheel:   Phase A=GPIO 34, Phase B=GPIO 35
//     Right Wheel:  Phase A=GPIO 32, Phase B=GPIO 33
//   ToF Hook:       GPIO 23 (optional active-LOW digital obstacle cutout)
//   Serial:         USB to Raspberry Pi 4 at 115200 baud.
//
// SERIAL COMMANDS (newline-terminated):
//   V,<left_tps>,<right_tps>   Closed-loop velocity target (ticks/s)
//   D,<left_duty>,<right_duty> Open-loop duty target (-1.0 .. +1.0)
//   P,<kp>,<ki>,<kd>,<maxTps>,<minDuty>,<signL>,<signR>  Update tuning
//   S                          Instant hardware E-STOP (bypasses ramp)
//   C                          Clear latched stall fault / E-STOP state
// ============================================================================

#include <Arduino.h>
#include <driver/gpio.h>

// ---- Motor & Encoder Pins (Verified Wiring) ----
#define ENA 25
#define IN1 26
#define IN2 27
#define IN3 14
#define IN4 12
#define ENB 13

#define L_ENC_A 34
#define L_ENC_B 35
#define R_ENC_A 32
#define R_ENC_B 33

// ---- ToF Obstacle Sensor Hook ----
// Set TOF_SENSOR_ENABLED to true once physical sensor is connected
#define TOF_SENSOR_ENABLED false
#define TOF_INPUT_PIN 23          // Active LOW digital sensor output
#define TOF_ACTIVE_LOW true       // LOW = Obstacle detected

// ---- Timing & PWM ----
const int PWM_FREQ = 2000;
const int PWM_BITS = 8;
const int PWM_MAX = 255;
const unsigned long CMD_TIMEOUT_MS = 400;     // Safety: auto-stop if no command in 400 ms
const unsigned long LOOP_MS = 20;              // 50 Hz control loop & telemetry
const unsigned long FAULT_MS = 1500;           // Stall fault timeout

// ---- v1.2 Soft-Start & Reversal Protection (lightweight, full top speed preserved) ----
const float MAX_DUTY_SLEW_UP = 3.0f;           // Duty/sec accelerating (0 -> 100% in ~333 ms)
const float MAX_DUTY_SLEW_DOWN = 6.0f;         // Duty/sec decelerating (100% -> 0 in ~167 ms)
const unsigned long REV_DEADTIME_MS = 50;      // Zero-crossing coast pause before polarity flip
const float DUTY_EPS = 0.005f;

// ---- Tuning (overwritten by Pi with P,...) ----
float kp = 0.8f, ki = 2.0f, kd = 0.0f;
float maxTps = 2000.0f;                        // Ticks/s at 100% duty
float minDuty = 0.30f;                         // Starting duty to break static friction
int encSign[2] = {1, 1};

// ---- Encoder State ----
volatile long ticks[2] = {0, 0};
volatile uint8_t qstate[2] = {0, 0};
static const int8_t DRAM_ATTR QEM[16] = {0, -1, 1, 0, 1, 0, 0, -1, -1, 0, 0, 1, 0, 1, -1, 0};

void IRAM_ATTR isr0() {
  uint8_t s = (gpio_get_level((gpio_num_t)L_ENC_A) << 1) | gpio_get_level((gpio_num_t)L_ENC_B);
  qstate[0] = ((qstate[0] << 2) | s) & 0x0F;
  ticks[0] = ticks[0] + QEM[qstate[0]];
}

void IRAM_ATTR isr1() {
  uint8_t s = (gpio_get_level((gpio_num_t)R_ENC_A) << 1) | gpio_get_level((gpio_num_t)R_ENC_B);
  qstate[1] = ((qstate[1] << 2) | s) & 0x0F;
  ticks[1] = ticks[1] + QEM[qstate[1]];
}

// ---- Control State ----
float target[2] = {0, 0};                      // Ticks/s
float measured[2] = {0, 0};                    // Ticks/s (filtered, sign-corrected)
float integ[2] = {0, 0};
float prevEn[2] = {0, 0};
float duty[2] = {0, 0};                        // Desired pre-ramp duty
float appliedDuty[2] = {0, 0};                 // Actual slew-limited duty sent to L298N
float dutyCmd[2] = {0, 0};                     // Open-loop duty command
int8_t lastDir[2] = {0, 0};                    // Last non-zero direction (-1, 0, +1)
unsigned long zeroSinceMs[2] = {0, 0};         // Timestamp when appliedDuty reached 0
long prevRaw[2] = {0, 0};
unsigned long stuckSince[2] = {0, 0};
unsigned long lastCmdMs = 0, lastLoopMs = 0;
bool openLoop = false;
bool fault = false;
bool tofObstacle = false;
bool estopActive = false;
String line;

void pwmBegin() {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcAttach(ENA, PWM_FREQ, PWM_BITS);
  ledcAttach(ENB, PWM_FREQ, PWM_BITS);
#else
  ledcSetup(0, PWM_FREQ, PWM_BITS);
  ledcAttachPin(ENA, 0);
  ledcSetup(1, PWM_FREQ, PWM_BITS);
  ledcAttachPin(ENB, 1);
#endif
}

void pwmWrite(int channel, int d) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcWrite(channel == 0 ? ENA : ENB, d);
#else
  ledcWrite(channel, d);
#endif
}

void setMotor(int channel, int inA, int inB, float v) {
  v = constrain(v, -1.0f, 1.0f);
  int d = (int)(fabsf(v) * PWM_MAX + 0.5f);
  if (v > 0.001f) {
    digitalWrite(inA, HIGH);
    digitalWrite(inB, LOW);
    pwmWrite(channel, d);
  } else if (v < -0.001f) {
    digitalWrite(inA, LOW);
    digitalWrite(inB, HIGH);
    pwmWrite(channel, d);
  } else {
    pwmWrite(channel, 0);
    digitalWrite(inA, LOW);
    digitalWrite(inB, LOW);
  }
}

void applyMotors() {
  setMotor(0, IN1, IN2, appliedDuty[0]);
  setMotor(1, IN3, IN4, appliedDuty[1]);
}

// Immediate coast-stop: bypasses soft-start ramp and cuts PWM to 0 immediately
void stopAll() {
  unsigned long now = millis();
  target[0] = target[1] = 0.0f;
  duty[0] = duty[1] = 0.0f;
  appliedDuty[0] = appliedDuty[1] = 0.0f;
  dutyCmd[0] = dutyCmd[1] = 0.0f;
  integ[0] = integ[1] = 0.0f;
  prevEn[0] = prevEn[1] = 0.0f;
  stuckSince[0] = stuckSince[1] = 0;
  zeroSinceMs[0] = zeroSinceMs[1] = now;
  applyMotors();
}

// Hardware E-STOP ('S\n'): bypasses ramp, cuts PWM immediately, holds off until next valid cmd
void emergencyStop() {
  estopActive = true;
  stopAll();
}

// Smooth PWM slew-rate limiter + direction-reversal zero-crossing dead-time
float slewMotorDuty(int i, float desired, float dt, unsigned long now) {
  desired = constrain(desired, -1.0f, 1.0f);
  if (fabsf(desired) < DUTY_EPS) desired = 0.0f;

  float cur = appliedDuty[i];
  int8_t curDir = (cur > DUTY_EPS) ? 1 : ((cur < -DUTY_EPS) ? -1 : 0);
  int8_t desiredDir = (desired > DUTY_EPS) ? 1 : ((desired < -DUTY_EPS) ? -1 : 0);

  float maxStepUp = MAX_DUTY_SLEW_UP * dt;
  float maxStepDown = MAX_DUTY_SLEW_DOWN * dt;

  if (curDir != 0 && desiredDir == -curDir) {
    // Reversing while moving: ramp down to zero first, then enforce dead-time
    if (cur > 0.0f) {
      cur -= maxStepDown;
      if (cur <= DUTY_EPS) {
        cur = 0.0f;
        lastDir[i] = 1;
        zeroSinceMs[i] = now;
      }
    } else {
      cur += maxStepDown;
      if (cur >= -DUTY_EPS) {
        cur = 0.0f;
        lastDir[i] = -1;
        zeroSinceMs[i] = now;
      }
    }
  } else if (curDir == 0) {
    // Currently at zero: enforce brief dead-time if flipping polarity
    if (desiredDir != 0) {
      if (lastDir[i] != 0 && desiredDir == -lastDir[i] && (now - zeroSinceMs[i]) < REV_DEADTIME_MS) {
        cur = 0.0f;
      } else {
        lastDir[i] = desiredDir;
        float step = fminf(fabsf(desired), maxStepUp);
        cur = (desiredDir > 0) ? step : -step;
      }
    } else {
      cur = 0.0f;
      if (lastDir[i] != 0 && (now - zeroSinceMs[i]) >= REV_DEADTIME_MS) {
        lastDir[i] = 0;
      }
    }
  } else {
    // Same direction or ramping down to zero
    float diff = desired - cur;
    bool accelerating = fabsf(desired) > fabsf(cur);
    float maxStep = accelerating ? maxStepUp : maxStepDown;
    if (fabsf(diff) <= maxStep) {
      cur = desired;
    } else {
      cur += (diff > 0.0f) ? maxStep : -maxStep;
    }
    if (fabsf(cur) < DUTY_EPS && desiredDir == 0) {
      cur = 0.0f;
      lastDir[i] = curDir;
      zeroSinceMs[i] = now;
    }
  }

  appliedDuty[i] = cur;
  return cur;
}

// ---- Check ToF Obstacle Hook ----
bool checkTofObstacle() {
#if TOF_SENSOR_ENABLED
  int val = digitalRead(TOF_INPUT_PIN);
  return TOF_ACTIVE_LOW ? (val == LOW) : (val == HIGH);
#else
  return false;
#endif
}

void controlStep(float dt) {
  long raw[2];
  noInterrupts();
  raw[0] = ticks[0];
  raw[1] = ticks[1];
  interrupts();
  unsigned long now = millis();

  // Evaluate ToF sensor hook
  tofObstacle = checkTofObstacle();

  for (int i = 0; i < 2; i++) {
    float tps = encSign[i] * (float)(raw[i] - prevRaw[i]) / dt;
    prevRaw[i] = raw[i];
    measured[i] = 0.6f * tps + 0.4f * measured[i];

    // Safety cutouts: hardware E-STOP, latched fault, or ToF obstacle
    if (estopActive || fault || tofObstacle) {
      duty[i] = 0.0f;
      appliedDuty[i] = 0.0f;
      continue;
    }

    if (openLoop) {
      duty[i] = constrain(dutyCmd[i], -1.0f, 1.0f);
      slewMotorDuty(i, duty[i], dt, now);
      stuckSince[i] = 0;
      continue;
    }

    float tgt = target[i];
    float d = 0.0f;
    if (fabsf(tgt) < 0.03f * maxTps) {
      integ[i] = 0.0f;
      prevEn[i] = 0.0f;
    } else {
      float en = (tgt - measured[i]) / maxTps;
      integ[i] += en * dt;
      float lim = (ki > 0.001f) ? 0.4f / ki : 0.0f;
      integ[i] = constrain(integ[i], -lim, lim);
      float de = (en - prevEn[i]) / dt;
      prevEn[i] = en;
      float ff = minDuty + (1.0f - minDuty) * fminf(1.0f, fabsf(tgt) / maxTps);
      if (tgt < 0) ff = -ff;
      d = constrain(ff + kp * en + ki * integ[i] + kd * de, -1.0f, 1.0f);
    }
    duty[i] = d;
    float outDuty = slewMotorDuty(i, d, dt, now);

    // Safety: latched fault if driven hard (applied duty >= 0.9) but not moving or moving wrong way
    bool driven = fabsf(outDuty) >= 0.9f;
    bool wrongWay = measured[i] * tgt < 0 && fabsf(measured[i]) > 0.05f * maxTps;
    bool notMoving = fabsf(measured[i]) < 0.1f * fabsf(tgt);
    if (driven && (wrongWay || notMoving)) {
      if (stuckSince[i] == 0) stuckSince[i] = now;
      if (now - stuckSince[i] > FAULT_MS) fault = true;
    } else {
      stuckSince[i] = 0;
    }
  }

  if (estopActive || fault || tofObstacle) {
    stopAll();
  } else {
    applyMotors();
  }

  // Telemetry stream: E,<l>,<r>,<ms>,<fault>,<tof_stop>
  Serial.printf("E,%ld,%ld,%lu,%d,%d\n", raw[0], raw[1], now, fault ? 1 : 0, tofObstacle ? 1 : 0);
}

int parseFloats(const String &s, float *out, int maxn) {
  int n = 0;
  int start = s.indexOf(',');
  while (start >= 0 && n < maxn) {
    int next = s.indexOf(',', start + 1);
    String tok = (next < 0) ? s.substring(start + 1) : s.substring(start + 1, next);
    out[n++] = tok.toFloat();
    start = next;
  }
  return n;
}

void handleLine(const String &s) {
  if (s.length() < 1) return;
  float v[8];
  char c = s.charAt(0);
  if (c == 'S') {
    // Instant hardware E-STOP: bypasses soft-start ramp and cuts PWM immediately
    emergencyStop();
  } else if (c == 'V') {
    if (parseFloats(s, v, 8) >= 2) {
      estopActive = false;
      target[0] = v[0];
      target[1] = v[1];
      openLoop = false;
      lastCmdMs = millis();
    }
  } else if (c == 'D') {
    if (parseFloats(s, v, 8) >= 2) {
      estopActive = false;
      dutyCmd[0] = v[0];
      dutyCmd[1] = v[1];
      openLoop = true;
      lastCmdMs = millis();
    }
  } else if (c == 'P') {
    if (parseFloats(s, v, 8) >= 7) {
      kp = v[0];
      ki = v[1];
      kd = v[2];
      maxTps = fmaxf(v[3], 1.0f);
      minDuty = constrain(v[4], 0.0f, 0.9f);
      encSign[0] = v[5] < 0 ? -1 : 1;
      encSign[1] = v[6] < 0 ? -1 : 1;
    }
  } else if (c == 'C') {
    estopActive = false;
    fault = false;
    stuckSince[0] = stuckSince[1] = 0;
    integ[0] = integ[1] = 0;
  }
}

void readSerial() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n') {
      handleLine(line);
      line = "";
    } else if (c != '\r') {
      if (line.length() < 96) line += c;
      else line = "";
    }
  }
}

void setup() {
  pinMode(IN1, OUTPUT);
  pinMode(IN2, OUTPUT);
  pinMode(IN3, OUTPUT);
  pinMode(IN4, OUTPUT);
  pwmBegin();
  stopAll();

  // GPIO 34 & 35 are input-only pins (external pullups or sensor push-pull)
  pinMode(L_ENC_A, INPUT);
  pinMode(L_ENC_B, INPUT);
  // GPIO 32 & 33 support internal pullups
  pinMode(R_ENC_A, INPUT_PULLUP);
  pinMode(R_ENC_B, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(L_ENC_A), isr0, CHANGE);
  attachInterrupt(digitalPinToInterrupt(L_ENC_B), isr0, CHANGE);
  attachInterrupt(digitalPinToInterrupt(R_ENC_A), isr1, CHANGE);
  attachInterrupt(digitalPinToInterrupt(R_ENC_B), isr1, CHANGE);

#if TOF_SENSOR_ENABLED
  pinMode(TOF_INPUT_PIN, INPUT_PULLUP);
#endif

  Serial.begin(115200);
  lastCmdMs = lastLoopMs = millis();
  Serial.println("READY");
}

void loop() {
  readSerial();
  unsigned long now = millis();
  if (now - lastCmdMs > CMD_TIMEOUT_MS) {
    target[0] = target[1] = 0.0f;
    dutyCmd[0] = dutyCmd[1] = 0.0f;
  }
  if (now - lastLoopMs >= LOOP_MS) {
    float dt = (now - lastLoopMs) / 1000.0f;
    lastLoopMs = now;
    controlStep(dt);
  }
}

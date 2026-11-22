// ============================================================================
// esp32_l298n_enc_v2.ino — Version 2 Firmware for AMR Rover
// ============================================================================
// Preserves all safety logic (PID, 400ms watchdog, latched stall/fault detection)
// Hardware: ESP32 + L298N + Johnson DC gear motors with quadrature encoders.
//
// CONNECTIONS (Updated):
//   L298N Driver:
//     Left Motor:   ENA=GPIO 25 (PWM), IN1=GPIO 26, IN2=GPIO 27
//     Right Motor:  ENB=GPIO 13 (PWM), IN3=GPIO 14, IN4=GPIO 12
//     Jumpers removed on ENA/ENB; 12V battery to L298N 12V; common grounds.
//   Quadrature Encoders:
//     VCC:          ESP32 3.3V (Safe logic power for Hall sensors)
//     GND:          ESP32 GND (Shared ground)
//     Left Wheel:   Phase A=GPIO 34, Phase B=GPIO 35
//     Right Wheel:  Phase A=GPIO 32, Phase B=GPIO 33
//   Serial:         USB to Raspberry Pi 4 at 115200 baud.
//
// V2 ENHANCEMENTS:
//   - Clean hook for future ToF obstacle sensor (GPIO 23):
//     directly cuts motor duty on ESP32 hardware level if obstacle detected.
//   - Telemetry reports: E,<left_ticks>,<right_ticks>,<millis>,<fault>,<tof_stop>
// ============================================================================

#include <Arduino.h>
#include <driver/gpio.h>

// ---- Motor & Encoder Pins (Updated Wiring) ----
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

// ---- V2 Hook: ToF Obstacle Sensor ----
// Set TOF_SENSOR_ENABLED to true once physical sensor is connected
#define TOF_SENSOR_ENABLED false
#define TOF_INPUT_PIN 23          // Active LOW digital sensor output (or I2C sensor)
#define TOF_ACTIVE_LOW true       // LOW = Obstacle detected

const int PWM_FREQ = 2000;
const int PWM_BITS = 8;
const int PWM_MAX = 255;
const unsigned long CMD_TIMEOUT_MS = 400;     // Safety: auto-stop if no command in 400ms
const unsigned long LOOP_MS = 20;              // 50 Hz control loop & reporting
const unsigned long FAULT_MS = 1500;           // Stall fault timeout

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
float duty[2] = {0, 0};
float dutyCmd[2] = {0, 0};
long prevRaw[2] = {0, 0};
unsigned long stuckSince[2] = {0, 0};
unsigned long lastCmdMs = 0, lastLoopMs = 0;
bool openLoop = false;
bool fault = false;
bool tofObstacle = false;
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
  } else if (v < -0.001f) {
    digitalWrite(inA, LOW);
    digitalWrite(inB, HIGH);
  } else {
    digitalWrite(inA, LOW);
    digitalWrite(inB, LOW);
    d = 0;
  }
  pwmWrite(channel, d);
}

void applyMotors() {
  setMotor(0, IN1, IN2, duty[0]);
  setMotor(1, IN3, IN4, duty[1]);
}

void stopAll() {
  target[0] = target[1] = 0;
  duty[0] = duty[1] = 0;
  dutyCmd[0] = dutyCmd[1] = 0;
  integ[0] = integ[1] = 0;
  applyMotors();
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

    // Safety cutouts: latched fault or ToF obstacle
    if (fault || tofObstacle) {
      duty[i] = 0;
      continue;
    }

    if (openLoop) {
      duty[i] = constrain(dutyCmd[i], -1.0f, 1.0f);
      stuckSince[i] = 0;
      continue;
    }

    float tgt = target[i];
    float d = 0;
    if (fabsf(tgt) < 0.03f * maxTps) {
      integ[i] = 0;
      prevEn[i] = 0;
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

    // Safety: latched fault if driven hard (duty >= 0.9) but not moving or moving wrong way
    bool driven = fabsf(d) >= 0.9f;
    bool wrongWay = measured[i] * tgt < 0 && fabsf(measured[i]) > 0.05f * maxTps;
    bool notMoving = fabsf(measured[i]) < 0.1f * fabsf(tgt);
    if (driven && (wrongWay || notMoving)) {
      if (stuckSince[i] == 0) stuckSince[i] = now;
      if (now - stuckSince[i] > FAULT_MS) fault = true;
    } else {
      stuckSince[i] = 0;
    }
  }

  if (fault || tofObstacle) {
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
  if (c == 'V') {
    if (parseFloats(s, v, 8) >= 2) {
      target[0] = v[0];
      target[1] = v[1];
      openLoop = false;
      lastCmdMs = millis();
    }
  } else if (c == 'D') {
    if (parseFloats(s, v, 8) >= 2) {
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
      if (line.length() < 60) line += c;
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
    target[0] = target[1] = 0;
    dutyCmd[0] = dutyCmd[1] = 0;
  }
  if (now - lastLoopMs >= LOOP_MS) {
    float dt = (now - lastLoopMs) / 1000.0f;
    lastLoopMs = now;
    controlStep(dt);
  }
}

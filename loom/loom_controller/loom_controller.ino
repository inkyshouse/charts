// ESP32 controller for the wall loom. Type commands in the Serial Monitor at
// 115200 baud with line ending "Newline". Type help to list them.
//
// The red button and its relay are the emergency stop. This program is not.
#include <Arduino.h>
#include <Preferences.h>
#include <esp_timer.h>
#include "config.h"
#include "loom_core.h"

static const int SPEED_PIN[] = {PIN_SHED_SPEED, PIN_BEAT_SPEED, PIN_WIND_SPEED};
static const int DIR_PIN[] = {PIN_SHED_DIR, PIN_BEAT_DIR, PIN_WIND_DIR};
static const bool FLIP[] = {FLIP_SHED, FLIP_BEAT, FLIP_WIND};

constexpr int FINGER_CHANNEL = 4;  // its own timer: the servo needs 50 Hz

static portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;
static volatile uint32_t last_loop_ms = 0;

static void pwmSetup(int pin, int channel, int hz = PWM_HZ, int bits = 8) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcAttachChannel(pin, hz, bits, channel);
#else
  ledcSetup(channel, hz, bits); ledcAttachPin(pin, channel);
#endif
}
static void pwmWrite(int pin, int channel, int duty) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcWrite(pin, duty);
#else
  ledcWrite(channel, duty);
#endif
}

// --- Rapier stepper: a one-shot timer fires each step and sets the next one.
static esp_timer_handle_t step_timer;
static volatile long steps_left = 0;
static long steps_done = 0;
static float top_speed = 0, step_accel = 0;  // steps/s, steps/s^2

static void onStep(void*) {
  portENTER_CRITICAL(&lock);
  bool go = steps_left > 0;
  if (go) { steps_left = steps_left - 1; steps_done++; }
  long left = steps_left, done = steps_done;
  portEXIT_CRITICAL(&lock);
  if (!go) return;
  digitalWrite(PIN_STEP, HIGH); delayMicroseconds(5); digitalWrite(PIN_STEP, LOW);
  if (left == 0) return;
  float v = sqrtf(2 * step_accel * min(done, left));
  v = constrain(v, 100.0f, top_speed);
  esp_timer_start_once(step_timer, (uint64_t)(1e6f / v));
}

struct Esp32Hardware : Hardware {
  float target[3] = {0, 0, 0}, now_pct[3] = {0, 0, 0};
  Settings* settings = nullptr;

  void motor(Motor m, float pct) override {
    if (pct != 0) {
      bool forward = (pct > 0) != FLIP[m];
      digitalWrite(DIR_PIN[m], forward ? HIGH : LOW);
    } else { now_pct[m] = 0; pwmWrite(SPEED_PIN[m], m, 0); }
    target[m] = fabsf(pct);
  }
  void ramp(uint32_t dt) {
    for (int m = 0; m < 3; m++) {
      if (target[m] == 0 || now_pct[m] >= target[m]) continue;
      now_pct[m] = min(target[m], now_pct[m] + target[m] * dt / RAMP_MS);
      pwmWrite(SPEED_PIN[m], m, lroundf(now_pct[m] * 2.55f));
    }
  }
  void rapierMove(long steps, float sps) override {
    rapierStop();
    digitalWrite(PIN_STEP_DIR, ((steps > 0) != FLIP_RAPIER) ? HIGH : LOW);
    top_speed = max(sps, 100.0f);
    step_accel = 20 * settings->steps_per_in;  // 20 in/s^2
    portENTER_CRITICAL(&lock); steps_done = 0; steps_left = labs(steps); portEXIT_CRITICAL(&lock);
    esp_timer_start_once(step_timer, 1000);
  }
  void rapierStop() override {
    portENTER_CRITICAL(&lock); steps_left = 0; portEXIT_CRITICAL(&lock);
    esp_timer_stop(step_timer);
  }
  long rapierLeft() override { return steps_left; }
  void rapierHold(bool on) override { digitalWrite(PIN_STEP_ENABLE, on ? STEPPER_ON_LEVEL : !STEPPER_ON_LEVEL); }
  void finger(bool holding) override {
    float us = holding ? settings->finger_hold_us : settings->finger_off_us;
    pwmWrite(PIN_FINGER, FINGER_CHANNEL, lroundf(us * 16384 / 20000));
  }
  void say(const char* text) override { Serial.println(text); }
  void save(const Settings& s) override {
    Preferences p; p.begin("loom", false);
    for (auto& i : SETTINGS) {
      p.putFloat(i.name, s.*i.field);
      last_loop_ms = millis();  // flash writes are slow; motors are already off here
    }
    p.end();
  }
  void load(Settings& s) {
    Preferences p; p.begin("loom", false);
    for (auto& i : SETTINGS) {
      float v = p.getFloat(i.name, s.*i.field);
      if (v >= i.lo && v <= i.hi) s.*i.field = v;
    }
    p.end();
  }
};

static Esp32Hardware hw;
static Loom loom(hw);

// If the main loop hangs for a quarter second, turn the motors off and restart.
static void onDeadman(void*) {
  if (millis() - last_loop_ms < 250) return;
  for (int i = 0; i < 3; i++) { pinMode(SPEED_PIN[i], OUTPUT); digitalWrite(SPEED_PIN[i], LOW); }
  digitalWrite(PIN_STEP_ENABLE, !STEPPER_ON_LEVEL);
  esp_restart();
}

struct Switch {
  int pin; bool stable = true; bool raw = true; uint32_t changed = 0;
  bool read(uint32_t now) {
    bool r = digitalRead(pin) == HIGH;  // normally closed to ground: high = pressed
    if (r != raw) { raw = r; changed = now; }
    if (now - changed >= DEBOUNCE_MS) stable = raw;
    return stable;
  }
};
static Switch sw_a{PIN_SW_SHED_A}, sw_b{PIN_SW_SHED_B}, sw_top{PIN_SW_BEATER_UP}, sw_parked{PIN_SW_PARKED}, sw_reach{PIN_SW_REACH}, sw_weft{PIN_WEFT};

void setup() {
  for (int i = 0; i < 3; i++) {
    pinMode(DIR_PIN[i], OUTPUT); digitalWrite(DIR_PIN[i], LOW);
    pwmSetup(SPEED_PIN[i], i); pwmWrite(SPEED_PIN[i], i, 0);
  }
  digitalWrite(PIN_STEP_ENABLE, !STEPPER_ON_LEVEL); pinMode(PIN_STEP_ENABLE, OUTPUT);
  pinMode(PIN_STEP, OUTPUT); pinMode(PIN_STEP_DIR, OUTPUT);
  for (int p : {PIN_SW_SHED_A, PIN_SW_BEATER_UP, PIN_SW_PARKED, PIN_SW_REACH}) pinMode(p, INPUT_PULLUP);
  pinMode(PIN_WEFT, INPUT);
  if (PIN_SW_SHED_B >= 0) pinMode(PIN_SW_SHED_B, INPUT_PULLUP);
  pinMode(PIN_MOTOR_POWER, INPUT_PULLDOWN);

  Serial.begin(115200);
  hw.settings = &loom.set;
  hw.load(loom.set);
  pwmSetup(PIN_FINGER, FINGER_CHANNEL, 50, 14);
  hw.finger(false);

  esp_timer_create_args_t step_args = {}; step_args.callback = onStep; step_args.name = "step";
  ESP_ERROR_CHECK(esp_timer_create(&step_args, &step_timer));
  last_loop_ms = millis();
  static esp_timer_handle_t deadman;
  esp_timer_create_args_t dead_args = {}; dead_args.callback = onDeadman; dead_args.name = "deadman";
  ESP_ERROR_CHECK(esp_timer_create(&dead_args, &deadman));
  ESP_ERROR_CHECK(esp_timer_start_periodic(deadman, 50000));

  Serial.println("Loom ready. Nothing moves until you type a command. Type help.");
}

void loop() {
  static uint32_t last = millis();
  static char line[80]; static size_t len = 0;
  uint32_t now = millis();
  last_loop_ms = now;

  Inputs in;
  in.power = digitalRead(PIN_MOTOR_POWER) == HIGH;
  in.shed_a = sw_a.read(now); in.beater_up = sw_top.read(now);
  in.parked = sw_parked.read(now); in.reached = sw_reach.read(now);
  in.weft = !sw_weft.read(now);  // contact open = slack, broken or finished
  in.has_shed_b = PIN_SW_SHED_B >= 0;
  in.shed_b = in.has_shed_b && sw_b.read(now);

  hw.ramp(now - last); last = now;
  loom.tick(now, in);

  while (Serial.available()) {
    char c = Serial.read();
    if (c == '!') { len = 0; loom.stopNow(); }
    else if (c == '\n' || c == '\r') { line[len] = 0; if (len) loom.command(line); len = 0; }
    else if (len < sizeof line - 1) line[len++] = c;
  }
  delay(1);
}

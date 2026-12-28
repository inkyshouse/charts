// The loom's sequence and safety checks. Plain C++ with no ESP32 calls, so the
// tests in ../test run this exact file on a computer.
//
// One row: open shed -> pass shuttle -> beat -> wind on when due.
// Interlocks: the beater comes down and the shed turns only with the shuttle
// seen at one end; the shuttle moves only with the beater seen at the top.
#pragma once
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

constexpr uint32_t RAMP_MS = 200;  // DC motor soft start, done by the hardware layer

struct Settings {
  float calibrated = 0;       // set to 1 after tuning; "weave" refuses until then
  float shed_pct = 40;        // motor speeds, percent
  float beat_pct = 40;
  float wind_pct = 40;
  float shed_max_ms = 8000;   // longest allowed half turn of the shed disc
  float beat_down_ms = 700;   // how long to pull the beater down
  float beat_max_ms = 4000;   // longest allowed return to the top
  float wind_ips = 0.28f;     // cloth wound per second on a bare 2 in roller
  float rows_per_in = 8;
  float wind_step_in = 0.25f; // wind on each time this much cloth is due
  float cloth_thick = 0.06f;  // in, corrects for the roller getting fatter
  float wound_in = 0;         // cloth on the roller now; set to 0 for new cloth
  float travel_in = 40.4f;    // shuttle travel, end to end
  float shuttle_ips = 6;
  float steps_per_in = 353.7f;// 200 x 8 microsteps on a 1.44 in cord groove
  float bobbin_rows = 2;      // pause for a new bobbin after this many rows; 0 = off
};

struct SettingInfo { const char* name; float Settings::*field; float lo, hi; };
static const SettingInfo SETTINGS[] = {
  {"calibrated", &Settings::calibrated, 0, 1},
  {"shed_pct", &Settings::shed_pct, 5, 100},
  {"beat_pct", &Settings::beat_pct, 5, 100},
  {"wind_pct", &Settings::wind_pct, 5, 100},
  {"shed_max_ms", &Settings::shed_max_ms, 500, 20000},
  {"beat_down_ms", &Settings::beat_down_ms, 50, 5000},
  {"beat_max_ms", &Settings::beat_max_ms, 500, 10000},
  {"wind_ips", &Settings::wind_ips, 0.02f, 5},
  {"rows_per_in", &Settings::rows_per_in, 1, 60},
  {"wind_step_in", &Settings::wind_step_in, 0.05f, 1},
  {"cloth_thick", &Settings::cloth_thick, 0.005f, 0.5f},
  {"wound_in", &Settings::wound_in, 0, 1000},
  {"travel_in", &Settings::travel_in, 5, 45},
  {"shuttle_ips", &Settings::shuttle_ips, 0.5f, 12},
  {"steps_per_in", &Settings::steps_per_in, 20, 5000},
  {"bobbin_rows", &Settings::bobbin_rows, 0, 10000},
};

struct Inputs {
  bool power;               // stop relay is on
  bool shed_a, shed_b;      // pressed
  bool beater_up, left, right;
  bool has_shed_b;
};

enum Motor { SHED, BEAT, WIND };

struct Hardware {
  // Percent. BEAT: + pulls the beater down, - returns it to the top.
  virtual void motor(Motor m, float pct) = 0;
  virtual void shuttleMove(long steps, float steps_per_s) = 0;  // + is right; ramps itself
  virtual void shuttleStop() = 0;                                // stop at once
  virtual bool shuttleBusy() = 0;
  virtual void shuttleHold(bool on) = 0;
  virtual void say(const char* text) = 0;
  virtual void save(const Settings& s) = 0;
};

class Loom {
 public:
  enum State { IDLE, COUNTDOWN, HOME_BEATER, HOME_SHED, HOME_TURN, SHED_MOVE, PASS,
               PASS_CREEP, BEAT_DOWN, BEAT_HOLD, BEAT_UP, WINDING, JOG, FAULT };

  Settings set;
  State state = IDLE;
  bool homed = false;
  char next_shed = 'a';
  char shed_at = '?';
  long rows = 0;

  explicit Loom(Hardware& h) : hw(h) {}

  void tick(uint32_t now_ms, const Inputs& i) {
    now = now_ms; in = i;
    if (moving() && !in.power) { halt("Motor power is off (stop button or relay)."); return; }
    if (homed && !in.power) { homed = false; }
    if (moving() && in.left && in.right) { halt("Both shuttle switches read pressed. Check for a broken wire."); return; }

    switch (state) {
      case IDLE: case FAULT: break;
      case COUNTDOWN: if (since() >= 3000) begin(); break;

      case HOME_BEATER:
        if (in.beater_up) { hw.motor(BEAT, 0); turnShed(HOME_SHED); }
        else if (since() > set.beat_max_ms) halt("Beater did not reach the top.");
        break;
      case HOME_SHED:
        if (reachedA()) { hw.motor(SHED, 0); turnShed(HOME_TURN); }
        else if (since() > 2 * set.shed_max_ms) halt("Shed switch was never pressed.");
        break;
      case HOME_TURN:
        if (reachedA()) {
          hw.motor(SHED, 0);
          turn_ms = since() - RAMP_MS / 2.0f;
          shed_at = 'a'; homed = true;
          state = IDLE; hw.shuttleHold(false);
          sayf("Homed. One shed turn takes %.0f ms. Next row uses shed %c.", turn_ms, next_shed);
        } else if (since() > 2 * set.shed_max_ms) halt("Shed turn took too long.");
        break;

      case SHED_MOVE: shedMove(); break;
      case PASS: case PASS_CREEP: pass(); break;

      case BEAT_DOWN:
        if (since() >= set.beat_down_ms) {
          hw.motor(BEAT, 0);
          if (in.beater_up) halt("Beater did not leave the top. Check its cable and switch.");
          else enter(BEAT_HOLD);
        }
        break;
      case BEAT_HOLD:  // pause before reversing the motor
        if (since() >= 200) { hw.motor(BEAT, -set.beat_pct); enter(BEAT_UP); }
        break;
      case BEAT_UP:
        if (in.beater_up) { hw.motor(BEAT, 0); rowDone(); }
        else if (since() > set.beat_max_ms) halt("Beater did not return to the top.");
        break;

      case WINDING:
        if (since() >= wind_ms) {
          hw.motor(WIND, 0);
          set.wound_in += due_in; due_in = 0;
          nextRow();
        }
        break;

      case JOG:
        if (jog_shuttle ? !hw.shuttleBusy() : since() >= jog_ms) { allOff(); state = IDLE; hw.say("Jog done."); }
        break;
    }
  }

  // '!' must work at any time, so the hardware layer calls this directly.
  void stopNow() {
    if (moving()) halt("Stopped by you.");
    else { allOff(); hw.say("Nothing was moving."); }
  }

  void command(char* line) {
    char* cmd = strtok(line, " \t");
    if (!cmd) return;
    char* a = strtok(nullptr, " \t");
    char* b = strtok(nullptr, " \t");
    if (is(cmd, "stop")) return stopNow();
    if (is(cmd, "pause")) { rows_left = 0; hw.say(moving() ? "Will stop after this row." : "Nothing is weaving."); return; }
    if (is(cmd, "status")) return status();
    if (is(cmd, "help")) return help();
    if (moving()) { hw.say("Busy. Type ! to stop now, or pause to stop after this row."); return; }

    if (is(cmd, "clear")) { state = IDLE; hw.say("Cleared. Fix the cause, then type home."); return; }
    if (is(cmd, "set")) return change(a, b);
    if (is(cmd, "save")) { hw.save(set); hw.say("Saved."); return; }
    if (is(cmd, "next") && a && (is(a, "a") || is(a, "b"))) {
      next_shed = a[0]; check_cloth = false; sayf("Next row uses shed %c.", next_shed); return;
    }
    if (state == FAULT) { hw.say("Stopped by a fault. Fix it, then type clear."); return; }
    if (is(cmd, "home")) return start(DO_HOME, 0);
    if (is(cmd, "row")) return start(DO_WEAVE, 1);
    if (is(cmd, "weave")) {
      long n = a ? atol(a) : 0;
      if (n < 1 || n > 10000) { hw.say("Say how many rows, like: weave 20"); return; }
      if (set.calibrated < 1) { hw.say("Tune the loom first (see the guide), then: set calibrated 1"); return; }
      return start(DO_WEAVE, n);
    }
    if (is(cmd, "jog")) return jog(a, b);
    hw.say("Unknown command. Type help.");
  }

  bool moving() const { return state != IDLE && state != FAULT; }

  void status() {
    static const char* names[] = {"idle", "counting down", "homing beater", "homing shed", "timing shed",
      "opening shed", "passing shuttle", "passing shuttle", "beating", "beating", "beating", "winding on", "jogging", "FAULT"};
    sayf("%s | power %s | %s | rows %ld | shed %c, next %c | cloth %.1f in", names[state], in.power ? "on" : "OFF",
         homed ? "homed" : "not homed", rows, shed_at, next_shed, set.wound_in + due_in);
    sayf("Switches pressed: %s%s%s%s%s", in.shed_a ? "shed-a " : "", in.has_shed_b && in.shed_b ? "shed-b " : "",
         in.beater_up ? "beater-top " : "", in.left ? "shuttle-left " : "", in.right ? "shuttle-right" : "");
    if (state == FAULT) hw.say(fault);
  }

 private:
  enum Job { DO_HOME, DO_WEAVE };
  Hardware& hw;
  Inputs in{};
  Job job = DO_HOME;
  uint32_t now = 0, t0 = 0;
  float turn_ms = 0, due_in = 0, wind_ms = 0, jog_ms = 0;
  long rows_left = 0, since_bobbin = 0;
  bool left_a = false, left_b = false, jog_shuttle = false, check_cloth = false, left_start = false;
  int dir = 1;
  uint32_t a_to_b_ms = 0;
  char fault[96] = "";

  uint32_t since() const { return now - t0; }
  void enter(State s) { state = s; t0 = now; }
  static bool is(const char* a, const char* b) { return a && !strcmp(a, b); }
  bool shuttleAtEnd() const { return in.left != in.right; }

  void sayf(const char* f, ...) {
    char buf[200]; va_list v; va_start(v, f); vsnprintf(buf, sizeof buf, f, v); va_end(v); hw.say(buf);
  }
  void allOff() {
    hw.motor(SHED, 0); hw.motor(BEAT, 0); hw.motor(WIND, 0);
    hw.shuttleStop(); hw.shuttleHold(false);
  }
  void halt(const char* why) {
    allOff();
    if (state >= SHED_MOVE && state <= BEAT_UP) check_cloth = true;
    state = FAULT; homed = false; shed_at = '?'; rows_left = 0;
    snprintf(fault, sizeof fault, "%s", why);
    sayf("STOPPED: %s", why);
  }

  void start(Job j, long n) {
    if (!in.power) { hw.say("Motor power is off. Release the stop button and press reset."); return; }
    if (!shuttleAtEnd()) { hw.say("Put the shuttle and its carriage together at one end, so one shuttle switch is pressed."); return; }
    if (j == DO_WEAVE) {
      if (!homed) { hw.say("Type home first."); return; }
      if (check_cloth) { hw.say("The last row was cut short. Look at the cloth, then type next a or next b."); return; }
      if (!in.beater_up) { homed = false; hw.say("Beater is not at the top. Type home."); return; }
      if (set.bobbin_rows > 0 && since_bobbin >= set.bobbin_rows) since_bobbin = 0;  // user restarted after a refill
    }
    job = j; rows_left = n;
    hw.say("MOVING IN 3 SECONDS. Hands clear. Type ! to stop.");
    enter(COUNTDOWN);
  }
  void begin() {
    if (!shuttleAtEnd()) return halt("Shuttle moved during the countdown.");
    if (job == DO_HOME) {
      homed = false;
      if (!in.beater_up) hw.motor(BEAT, -set.beat_pct);
      enter(HOME_BEATER);
    } else openShed();
  }

  // --- Shed. The motor drives through a freewheel, so it only ever turns forward.
  void turnShed(State s) {
    left_a = left_b = false; hw.motor(SHED, set.shed_pct); enter(s);
  }
  // True on a fresh press: the switch must be seen released first.
  bool reachedA() { if (!in.shed_a) left_a = true; return left_a && in.shed_a; }
  bool reachedB() { if (!in.shed_b) left_b = true; return left_b && in.shed_b; }

  void openShed() {
    if (!in.beater_up) return halt("Beater is not at the top.");
    if (!shuttleAtEnd()) return halt("Shuttle is not at an end.");
    if (shed_at == next_shed) return startPass();
    turnShed(SHED_MOVE);
  }
  void shedMove() {
    if (!shuttleAtEnd()) return halt("Shuttle left its end while the shed was turning.");
    if (since() > set.shed_max_ms) return halt("Shed took too long to open.");
    if (next_shed == 'b') {
      bool a_seen = reachedA();
      if (a_seen) return halt("Shed turned past B. Check the shed B timing or switch.");
      bool there = in.has_shed_b ? reachedB() : since() >= turn_ms / 2 + RAMP_MS / 2.0f;
      if (!there) return;
      if (!left_a) return halt("Shed disc did not leave position A. Check its chain and switch.");
      a_to_b_ms = since();
    } else {
      if (!reachedA()) return;
      if (a_to_b_ms && !in.has_shed_b) {  // keep the timing right as the motor warms or the load changes
        float t = (a_to_b_ms - RAMP_MS / 2.0f) + (since() - RAMP_MS / 2.0f);
        if (fabsf(t - turn_ms) > 0.2f * turn_ms) return halt("Shed speed changed by over 20 percent.");
        turn_ms = t;
      }
    }
    hw.motor(SHED, 0);
    shed_at = next_shed;
    startPass();
  }

  // --- Shuttle. Fast to half an inch short, then creep onto the switch.
  void startPass() {
    if (!in.beater_up) return halt("Beater is not at the top.");
    if (!shuttleAtEnd()) return halt("Shuttle is not at an end.");
    dir = in.left ? 1 : -1; left_start = false;
    hw.shuttleHold(true);
    hw.shuttleMove(lround(dir * (set.travel_in - 0.5f) * set.steps_per_in), set.shuttle_ips * set.steps_per_in);
    enter(PASS);
  }
  void pass() {
    bool origin = dir > 0 ? in.left : in.right, target = dir > 0 ? in.right : in.left;
    if (!in.beater_up) return halt("Beater left the top during a shuttle pass.");
    if (!origin) left_start = true;
    if (target && left_start) {
      bool early = state == PASS && since() < 700 * set.travel_in / set.shuttle_ips;
      hw.shuttleStop();
      if (early) return halt("Shuttle switch was pressed too early.");
      hw.motor(BEAT, set.beat_pct); enter(BEAT_DOWN);
      return;
    }
    float limit = 1000 * set.travel_in / set.shuttle_ips + 5000;
    if (state == PASS && since() > 1500 && !left_start) return halt("Shuttle did not leave its end. Check the magnets and switch.");
    if (since() > limit) return halt("Shuttle pass took too long.");
    if (hw.shuttleBusy()) return;
    if (state == PASS) {
      hw.shuttleMove(lround(dir * 1.0f * set.steps_per_in), set.steps_per_in);
      enter(PASS_CREEP);
    } else halt("Shuttle did not arrive. It may be loose in the threads: lift it out by hand.");
  }

  // --- After the beat
  void rowDone() {
    rows++; since_bobbin++; if (rows_left > 0) rows_left--;
    next_shed = shed_at == 'a' ? 'b' : 'a';
    due_in += 1 / set.rows_per_in;
    if (due_in >= set.wind_step_in) {
      // Cloth on the roller makes it fatter, so each turn winds more.
      float dia = sqrtf(4 + 4 * set.cloth_thick * set.wound_in / 3.14159f);
      wind_ms = 1000 * due_in / (set.wind_ips * dia / 2) + RAMP_MS / 2;
      hw.motor(WIND, set.wind_pct); enter(WINDING);
    } else nextRow();
  }
  void nextRow() {
    bool refill = rows_left > 0 && set.bobbin_rows > 0 && since_bobbin >= set.bobbin_rows;
    if (rows_left > 0 && !refill) return openShed();
    hw.shuttleHold(false); state = IDLE; hw.save(set);
    if (refill) { sayf("Change the bobbin (press the stop button first). %ld rows were left, so then: weave %ld", rows_left, rows_left); rows_left = 0; }
    else sayf("Done. %ld rows woven.", rows);
  }

  void jog(const char* what, const char* amount) {
    float x = amount ? atof(amount) : 0;
    if (!in.power) { hw.say("Motor power is off."); return; }
    if (is(what, "shuttle")) {
      if (!in.beater_up) { hw.say("Beater must be at the top first: jog up 300"); return; }
      if (!(fabsf(x) > 0 && fabsf(x) <= 5)) { hw.say("Inches, up to 5. Plus is right: jog shuttle -1"); return; }
      homed = false; jog_shuttle = true; hw.shuttleHold(true);
      hw.shuttleMove(lround(x * set.steps_per_in), 2 * set.steps_per_in);
      enter(JOG); return;
    }
    if (!(x >= 1 && x <= 3000)) { hw.say("Use: jog shed|down|up|wind MILLISECONDS (up to 3000), or jog shuttle INCHES"); return; }
    bool shed = is(what, "shed"), down = is(what, "down"), up = is(what, "up"), wind = is(what, "wind");
    if (!shed && !down && !up && !wind) { hw.say("Jog what? shed, down, up, wind or shuttle"); return; }
    if ((shed || down) && !shuttleAtEnd()) { hw.say("Shuttle must be at one end first."); return; }
    if (shed && !in.beater_up) { hw.say("Beater must be at the top first: jog up 300"); return; }
    homed = false; jog_shuttle = false; jog_ms = x;
    if (shed) hw.motor(SHED, set.shed_pct);
    if (down) hw.motor(BEAT, set.beat_pct);
    if (up) hw.motor(BEAT, -set.beat_pct);
    if (wind) hw.motor(WIND, set.wind_pct);
    enter(JOG);
  }

  void change(const char* name, const char* value) {
    for (auto& s : SETTINGS) {
      if (!name) { sayf("%s = %g", s.name, set.*s.field); continue; }
      if (!is(name, s.name)) continue;
      if (value) {
        char* end; float v = strtof(value, &end);
        if (*end || !(v >= s.lo && v <= s.hi)) { sayf("%s must be %g to %g.", s.name, s.lo, s.hi); return; }
        set.*s.field = v;
        if (is(name, "shed_pct")) homed = false;  // shed timing must be measured again
      }
      sayf("%s = %g%s", s.name, set.*s.field, value ? " (type save to keep it)" : ""); return;
    }
    if (name) hw.say("No such setting. Type set to list them.");
  }
  void help() {
    hw.say("!  stop everything now");
    hw.say("home | row | weave N | pause | status | clear");
    hw.say("next a, next b   choose the shed for the next row");
    hw.say("jog shed|down|up|wind MS   jog shuttle INCHES");
    hw.say("set   set NAME VALUE   save");
  }
};

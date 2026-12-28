// The loom's sequence and safety checks. Plain C++ with no ESP32 calls, so the
// tests in ../test run this exact file on a computer.
//
// One row: rapier in -> finger holds the loop -> rapier out -> shed crosses over
// the yarn -> finger lets go -> beat -> wind on when due. The crossed shed is
// then already open for the next row. Each row is a loop: two strands.
// Interlocks: the beater comes down and the shed turns only with the rapier
// seen fully out ("parked"); the rapier moves only with the beater at the top.
// Homing proves the parked switch works before it trusts it.
//
// Springs lift the beater. The motor pulls it down through a clutch that lets go
// when motor power is lost, and only unwinds the cable on the way up. The cable
// is on a drum, so unwinding too far would pull the beater down again: every
// unwinding move is cut off at the top switch and after a set time.
//
// The release bar cuts motor power and lets both heddle harnesses go. No switch
// shows whether they are latched again, so after every loss of power the operator
// must type "latched" before the shed, beater or weaving will run.
#pragma once
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

constexpr uint32_t POWER_SETTLE_MS = 300;  // the drivers' capacitors charge through a soft-start resistor
constexpr uint32_t RAMP_MS = 200;  // DC motor soft start, done by the hardware layer

struct Settings {
  float calibrated = 0;       // set to 1 after tuning; "weave" refuses until then
  float shed_pct = 40;        // motor speeds, percent
  float beat_pct = 40;
  float wind_pct = 40;
  float shed_max_ms = 8000;   // longest allowed half turn of the shed disc
  float beat_down_ms = 700;   // how long to pull the beater down
  float beat_max_ms = 4000;   // longest allowed return to the top
  float wind_ips = 0.14f;     // cloth wound per second on a bare 2 in roller
  float rows_per_in = 8;
  float wind_step_in = 0.25f; // wind on each time this much cloth is due
  float cloth_thick = 0.06f;  // in, corrects for the roller getting fatter
  float wound_in = 0;         // cloth on the roller now; set to 0 for new cloth
  float stroke_in = 43.9f;    // rapier travel, parked switch to reach switch
  float rapier_ips = 8;
  float steps_per_in = 95.5f; // 200 x 8 microsteps / 16.755 in of tape per motor turn
  float finger_ms = 300;      // time for the finger servo to swing
  float finger_off_us = 1000; // servo pulse, finger out of the way
  float finger_hold_us = 2000;// servo pulse, finger holding the loop
  float weft_check = 1;       // 0 ignores the yarn sensor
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
  {"stroke_in", &Settings::stroke_in, 5, 60},
  {"rapier_ips", &Settings::rapier_ips, 0.5f, 40},
  {"steps_per_in", &Settings::steps_per_in, 20, 5000},
  {"finger_ms", &Settings::finger_ms, 50, 3000},
  {"finger_off_us", &Settings::finger_off_us, 500, 2500},
  {"finger_hold_us", &Settings::finger_hold_us, 500, 2500},
  {"weft_check", &Settings::weft_check, 0, 1},
};

struct Inputs {
  bool power;               // both stop contactors are closed
  bool shed_a, shed_b;      // pressed
  bool beater_up;
  bool parked, reached;     // rapier fully out, rapier at the far edge
  bool weft;                // yarn is taut
  bool has_shed_b;
};

enum Motor { SHED, BEAT, WIND };

struct Hardware {
  // Percent. BEAT: + pulls the beater down, - unwinds the cable so springs can lift it.
  // At 0 the BEAT driver must coast, not brake.
  // SHED must never be negative: it drives through a fixed cog, so the disc would turn backward.
  virtual void motor(Motor m, float pct) = 0;
  virtual void rapierMove(long steps, float steps_per_s) = 0;  // + is into the shed; ramps itself
  virtual void rapierStop() = 0;                                // stop at once
  virtual long rapierLeft() = 0;                                // steps still to go
  virtual void rapierHold(bool on) = 0;
  virtual void finger(bool holding) = 0;
  virtual void say(const char* text) = 0;
  virtual void save(const Settings& s) = 0;
};

class Loom {
 public:
  enum State { IDLE, COUNTDOWN, HOME_BEATER, HOME_RETRACT, HOME_TEST_OUT, HOME_TEST_BACK,
               HOME_SHED, HOME_TURN, SHED_MOVE, RAPIER_IN, IN_CREEP, FINGER_ON, RAPIER_OUT,
               OUT_CREEP, FINGER_OFF, BEAT_DOWN, BEAT_HOLD, BEAT_UP, WINDING, JOG,
               BENCH_LOOK, BENCH_DROP, FAULT };

  Settings set;
  State state = IDLE;
  bool homed = false;
  char next_shed = 'a';
  char shed_at = '?';
  long rows = 0;

  explicit Loom(Hardware& h) : hw(h) {}

  void tick(uint32_t now_ms, const Inputs& i) {
    now = now_ms; in = i;
    if (!i.power || !seen) { power_since = now; seen = true; }
    if (!i.power) latched = false;
    in.power = i.power && now - power_since >= POWER_SETTLE_MS;
    if (moving() && !in.power) { halt("Motor power is off: a red button, the shield, the release bar, or a contactor."); return; }
    if (homed && !in.power) { homed = false; }
    if (moving() && in.parked && in.reached) { halt("Parked and reach switches both read pressed. Check for a broken wire."); return; }

    switch (state) {
      case IDLE: case FAULT:
        if (in.beater_up) watch_beater = false;
        else if (watch_beater && since() >= 2000) {
          watch_beater = false;
          hw.say(in.power ? "WARNING: THE BEATER IS STILL DOWN. Press a red button to release it. Do not reach in."
                          : "WARNING: THE BEATER DID NOT RISE. Do not reach in. Check its springs, cable and clutch.");
        }
        break;
      case COUNTDOWN: if (since() >= 3000) begin(); break;

      case HOME_BEATER:
        if (in.beater_up) { hw.motor(BEAT, 0); homeRapier(); }
        else if (since() > set.beat_max_ms) halt("Beater is not at the top. Press a red button to release it, and check its switch.");
        break;
      // Pull the rapier out, push it in an inch to see the switch let go, and
      // pull it back. A broken switch wire can't pass this.
      case HOME_RETRACT:
        if (!beaterStillUp()) break;
        if (in.parked) { hw.rapierStop(); testPark(); }
        else if (!hw.rapierLeft()) halt("Rapier did not come back out. Pull it out by hand and check it.");
        break;
      case HOME_TEST_OUT:
        if (!beaterStillUp()) break;
        if (!in.parked) { hw.rapierStop(); creep(-1.5f, HOME_TEST_BACK); }
        else if (!hw.rapierLeft()) halt("Parked switch did not let go. Check its wire, and that the rapier moves.");
        break;
      case HOME_TEST_BACK:
        if (!beaterStillUp()) break;
        if (in.parked) {
          hw.rapierStop(); hw.finger(false);
          if (job == DO_BENCH) startIn(); else turnShed(HOME_SHED);
        }
        else if (!hw.rapierLeft()) halt("Rapier did not park again.");
        break;
      case HOME_SHED:
        if (!parkedStill()) break;
        if (reachedA()) { hw.motor(SHED, 0); turnShed(HOME_TURN); }
        else if (since() > 2 * set.shed_max_ms) halt("Shed switch was never pressed.");
        break;
      case HOME_TURN:
        if (!parkedStill()) break;
        if (reachedA()) {
          hw.motor(SHED, 0);
          turn_ms = since() - RAMP_MS / 2.0f;
          shed_at = 'a'; homed = true;
          state = IDLE; hw.rapierHold(false);
          sayf("Homed. One shed turn takes %.0f ms. Next row uses shed %c.", turn_ms, next_shed);
        } else if (since() > 2 * set.shed_max_ms) halt("Shed turn took too long.");
        break;

      case SHED_MOVE: shedMove(); break;
      case RAPIER_IN: case IN_CREEP: goIn(); break;
      case FINGER_ON: if (beaterStillUp() && since() >= set.finger_ms) startOut(); break;
      case RAPIER_OUT: case OUT_CREEP: goOut(); break;

      case FINGER_OFF:
        if (!parkedStill()) break;
        if (since() >= set.finger_ms) { hw.motor(BEAT, set.beat_pct); enter(BEAT_DOWN); }
        break;

      case BEAT_DOWN:
        if (!parkedStill()) break;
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
        else if (since() >= 0.7f * set.beat_down_ms) hw.motor(BEAT, 0);  // springs do the rest
        break;

      case WINDING:
        if (since() >= wind_ms) {
          hw.motor(WIND, 0);
          set.wound_in += due_in; due_in = 0;
          nextRow();
        }
        break;

      // Bench test: rapier and finger only, no shed, beater or winding.
      case BENCH_LOOK:  // time to see whether the finger has the loop
        if (parkedStill() && since() >= 2000) { hw.finger(false); enter(BENCH_DROP); }
        break;
      case BENCH_DROP:
        if (!parkedStill() || since() < set.finger_ms + 1000) break;
        strokes++; rows_left--;
        sayf("Stroke %ld done.", strokes);
        if (rows_left > 0) startIn();
        else { hw.rapierHold(false); state = IDLE; hw.say("Bench run finished."); }
        break;

      case JOG:
        if (jog_rapier ? !hw.rapierLeft() : since() >= jog_ms || (jog_up && in.beater_up)) { allOff(); enter(IDLE); watch_beater = jog_up; hw.say("Jog done."); }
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
    if (is(cmd, "latched")) {
      if (!in.power) { hw.say(OFF); return; }
      latched = true; hw.say("Both heddle releases confirmed. This lasts until motor power next goes off."); return;
    }
    if (state == FAULT) { hw.say("Stopped by a fault. Fix it, then type clear."); return; }
    if (is(cmd, "finger") && a) {
      if (!in.parked) { hw.say("Rapier must be fully out first."); return; }
      homed = false; hw.finger(is(a, "hold")); hw.say(is(a, "hold") ? "Finger holding." : "Finger off."); return;
    }
    if (is(cmd, "home")) return start(DO_HOME, 0);
    if (is(cmd, "row")) return start(DO_WEAVE, 1);
    if (is(cmd, "weave")) {
      long n = a ? atol(a) : 0;
      if (n < 1 || n > 10000) { hw.say("Say how many rows, like: weave 20"); return; }
      if (set.calibrated < 1) { hw.say("Tune the loom first (see the guide), then: set calibrated 1"); return; }
      return start(DO_WEAVE, n);
    }
    if (is(cmd, "bench")) {
      long n = a ? atol(a) : 0;
      if (n < 1 || n > 200) { hw.say("Say how many strokes, up to 200, like: bench 10. Never with a warp on the loom."); return; }
      return start(DO_BENCH, n);
    }
    if (is(cmd, "jog")) return jog(a, b);
    hw.say("Unknown command. Type help.");
  }

  bool moving() const { return state != IDLE && state != FAULT; }

  void status() {
    static const char* names[] = {"idle", "counting down", "homing beater", "homing rapier", "homing rapier", "homing rapier",
      "homing shed", "timing shed", "opening shed", "rapier going in", "rapier going in", "finger catching the loop",
      "rapier coming out", "rapier coming out", "finger letting go", "beating", "beating", "beating", "winding on", "jogging",
      "bench: check the loop", "bench: loop dropped", "FAULT"};
    sayf("%s | power %s, heddles %s | %s | rows %ld | shed %c, next %c | cloth %.1f in", names[state], in.power ? "on" : "OFF", latched ? "confirmed" : "NOT CONFIRMED",
         homed ? "homed" : "not homed", rows, shed_at, next_shed, set.wound_in + due_in);
    sayf("Switches pressed: %s%s%s%s%s| yarn %s", in.shed_a ? "shed-a " : "", in.has_shed_b && in.shed_b ? "shed-b " : "",
         in.beater_up ? "beater-top " : "", in.parked ? "parked " : "", in.reached ? "reach " : "", in.weft ? "taut" : "SLACK OR MISSING");
    if (state == FAULT) hw.say(fault);
  }

 private:
  enum Job { DO_HOME, DO_WEAVE, DO_BENCH };
  static constexpr const char* OFF = "Motor power is off. Close the shield, latch both heddle releases, push the bar up, free both red buttons, then press reset.";
  static constexpr const char* ASK = "Are both heddle releases latched? Look through the closed shield, then type: latched";
  Hardware& hw;
  Inputs in{};
  Job job = DO_HOME;
  uint32_t now = 0, t0 = 0, power_since = 0;
  bool latched = false, seen = false;
  float turn_ms = 0, due_in = 0, wind_ms = 0, jog_ms = 0;
  long rows_left = 0, strokes = 0;
  bool watch_beater = false, jog_up = false;
  bool left_a = false, left_b = false, jog_rapier = false, check_cloth = false, let_go = false, weft_lost = false, crossing = false;
  char shed_to = 'a';
  uint32_t slack_since = 0;
  uint32_t a_to_b_ms = 0;
  char fault[96] = "";

  uint32_t since() const { return now - t0; }
  void enter(State s) { state = s; t0 = now; }
  static bool is(const char* a, const char* b) { return a && !strcmp(a, b); }
  bool beaterStillUp() { if (in.beater_up) return true; halt("Beater left the top while the rapier was moving."); return false; }
  bool parkedStill() { if (in.parked) return true; halt("Rapier is not fully out."); return false; }

  void sayf(const char* f, ...) {
    char buf[200]; va_list v; va_start(v, f); vsnprintf(buf, sizeof buf, f, v); va_end(v); hw.say(buf);
  }
  void allOff() {
    hw.motor(SHED, 0); hw.motor(BEAT, 0); hw.motor(WIND, 0);
    hw.rapierStop(); hw.rapierHold(false);
  }
  void halt(const char* why) {
    allOff();
    if (job != DO_BENCH && state >= SHED_MOVE && state <= BEAT_UP) check_cloth = true;
    enter(FAULT); watch_beater = true; homed = false; shed_at = '?'; rows_left = 0;
    snprintf(fault, sizeof fault, "%s", why);
    sayf("STOPPED: %s", why);
  }

  void start(Job j, long n) {
    if (!in.power) { hw.say(OFF); return; }
    if (j != DO_BENCH && !latched) { hw.say(ASK); return; }
    if (j == DO_WEAVE) {
      if (!homed) { hw.say("Type home first."); return; }
      if (check_cloth) { hw.say("The last row was cut short. Look at the cloth, then type next a or next b."); return; }
      if (!in.beater_up) { homed = false; hw.say("Beater is not at the top. Type home."); return; }
      if (!in.parked) { homed = false; hw.say("Rapier is not fully out. Type home."); return; }
      if (set.weft_check > 0 && !in.weft) { hw.say("No tension on the yarn. Thread it, then try again."); return; }
    }
    if (j == DO_BENCH) {
      if (!in.beater_up) { hw.say("Beater must be at the top first."); return; }
      if (set.weft_check > 0 && !in.weft) { hw.say("No tension on the yarn. Thread it, or: set weft_check 0"); return; }
      strokes = 0;
    }
    job = j; rows_left = n;
    hw.say("MOVING IN 3 SECONDS. Hands clear. Type ! to stop.");
    enter(COUNTDOWN);
  }
  void begin() {
    hw.rapierHold(true);
    if (job == DO_BENCH) { homed = false; hw.finger(false); homeRapier(); }
    else if (job == DO_HOME) {
      homed = false;
      enter(HOME_BEATER);  // springs lift it; unwinding from an unknown spot could pull it down
    } else openShed();
  }

  void creep(float inches, State s) {
    hw.rapierMove(lround(inches * set.steps_per_in), 1.5f * set.steps_per_in); enter(s);
  }
  void homeRapier() {
    if (in.parked) return testPark();
    creep(-(set.stroke_in + 2), HOME_RETRACT);
  }
  void testPark() { creep(1, HOME_TEST_OUT); }

  // --- Shed. The motor drives through a fixed cog, so the program must only ever turn it forward.
  void turnShed(State s) {
    left_a = left_b = false; hw.motor(SHED, set.shed_pct); enter(s);
  }
  // True on a fresh press: the switch must be seen released first.
  bool reachedA() { if (!in.shed_a) left_a = true; return left_a && in.shed_a; }
  bool reachedB() { if (!in.shed_b) left_b = true; return left_b && in.shed_b; }

  void openShed() {
    if (!in.beater_up) return halt("Beater is not at the top.");
    if (!in.parked) return halt("Rapier is not fully out.");
    if (shed_at == next_shed) return startIn();
    crossing = false; shed_to = next_shed; turnShed(SHED_MOVE);
  }
  void shedMove() {
    if (!parkedStill()) return;
    if (since() > set.shed_max_ms) return halt("Shed took too long to open.");
    if (shed_to == 'b') {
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
    shed_at = shed_to;
    if (crossing) { hw.finger(false); enter(FINGER_OFF); }  // crossed threads now grip the yarn
    else startIn();
  }

  // --- Rapier. Fast to half an inch short of each switch, then creep onto it.
  // A press only counts near the end of the stroke, so a wire that breaks part
  // way can't pass for the rapier having arrived.
  void fast(int dir, State s) {
    let_go = false;
    hw.rapierMove(lround(dir * (set.stroke_in - 0.5f) * set.steps_per_in), set.rapier_ips * set.steps_per_in);
    enter(s);
  }
  bool nearEnd() { return hw.rapierLeft() <= 0.3f * set.steps_per_in; }
  float gone() { return set.stroke_in - 0.5f - hw.rapierLeft() / set.steps_per_in; }

  void startIn() {
    if (!in.beater_up) return halt("Beater is not at the top.");
    if (!in.parked) return halt("Rapier is not fully out.");
    weft_lost = false; slack_since = now;
    fast(1, RAPIER_IN);
  }
  void goIn() {
    if (!beaterStillUp()) return;
    if (!in.parked) let_go = true;
    if (state == RAPIER_IN) {
      if (!let_go && gone() > 2) return halt("Parked switch did not let go. Check its wire, and that the rapier moves.");
      if (in.reached && !nearEnd()) return halt("Reach switch was pressed too early. Check its wire.");
      if (let_go && in.parked) return halt("Parked switch was pressed with the rapier in the threads. Check its wire.");
      if (weftGone(gone() > 4)) { weft_lost = true; hw.rapierStop(); return retract(); }
    }
    if (in.reached) { hw.rapierStop(); hw.finger(true); enter(FINGER_ON); return; }
    if (hw.rapierLeft()) return;
    if (state == RAPIER_IN) creep(1, IN_CREEP);
    else halt("Rapier did not reach the far edge. It may have buckled or caught a thread.");
  }
  // Yarn slack for 150 ms while the rapier is pulling it.
  bool weftGone(bool pulling) {
    if (in.weft || !pulling || set.weft_check < 1) { slack_since = now; return false; }
    return now - slack_since >= 150;
  }
  void retract() { creep(-(set.stroke_in + 2), OUT_CREEP); let_go = true; }
  void startOut() { fast(-1, RAPIER_OUT); }
  void goOut() {
    if (!beaterStillUp()) return;
    if (!in.reached) let_go = true;
    if (state == RAPIER_OUT) {
      if (!let_go && gone() > 2) return halt("Reach switch did not let go. Check its wire, and that the rapier moves.");
      if (in.parked && !nearEnd()) return halt("Parked switch was pressed too early. Check its wire.");
    }
    if (in.parked) {
      hw.rapierStop();
      if (weft_lost && job == DO_BENCH) {
        hw.rapierHold(false); state = IDLE; rows_left = 0;
        sayf("The yarn went slack, broke or ran out after %ld full strokes.", strokes); return;
      }
      if (job == DO_BENCH) { enter(BENCH_LOOK); return; }
      if (weft_lost) {
        hw.rapierHold(false); state = IDLE; check_cloth = true; hw.save(set);
        sayf("The yarn broke or ran out in shed %c. %ld rows were left. Press the stop button, thread it and clear the loose end.", shed_at, rows_left);
        rows_left = 0; return;
      }
      crossing = true; shed_to = shed_at == 'a' ? 'b' : 'a';
      turnShed(SHED_MOVE);
      return;
    }
    if (hw.rapierLeft()) return;
    if (state == RAPIER_OUT) creep(-1, OUT_CREEP);
    else halt("Rapier did not come fully out.");
  }

  // --- After the beat
  void rowDone() {
    rows++; if (rows_left > 0) rows_left--;
    next_shed = shed_at;  // it has already crossed over
    due_in += 1 / set.rows_per_in;
    if (due_in >= set.wind_step_in) {
      // Cloth on the roller makes it fatter, so each turn winds more.
      float dia = sqrtf(4 + 4 * set.cloth_thick * set.wound_in / 3.14159f);
      wind_ms = 1000 * due_in / (set.wind_ips * dia / 2) + RAMP_MS / 2;
      hw.motor(WIND, set.wind_pct); enter(WINDING);
    } else nextRow();
  }
  void nextRow() {
    if (rows_left > 0) return openShed();
    hw.rapierHold(false); state = IDLE; hw.save(set);
    sayf("Done. %ld rows woven.", rows);
  }

  void jog(const char* what, const char* amount) {
    float x = amount ? atof(amount) : 0;
    if (!in.power) { hw.say(OFF); return; }
    jog_up = false;
    if (is(what, "rapier")) {
      if (!in.beater_up) { hw.say("Beater must be at the top first: jog up 300"); return; }
      if (!(fabsf(x) > 0 && fabsf(x) <= 5)) { hw.say("Inches, up to 5. Plus is into the shed: jog rapier -1"); return; }
      homed = false; jog_rapier = true; hw.rapierHold(true);
      hw.rapierMove(lround(x * set.steps_per_in), 2 * set.steps_per_in);
      enter(JOG); return;
    }
    if (!(x >= 1 && x <= 3000)) { hw.say("Use: jog shed|down|up|wind MILLISECONDS (up to 3000), or jog rapier INCHES"); return; }
    bool shed = is(what, "shed"), down = is(what, "down"), up = is(what, "up"), wind = is(what, "wind");
    if (!shed && !down && !up && !wind) { hw.say("Jog what? shed, down, up, wind or rapier"); return; }
    if ((shed || down) && !in.parked) { hw.say("Rapier must be fully out first: jog rapier -1"); return; }
    if (shed && !in.beater_up) { hw.say("Beater must be at the top first: jog up 300"); return; }
    if ((shed || down) && !latched) { hw.say(ASK); return; }
    if (up && in.beater_up) { hw.say("Beater is already at the top."); return; }
    homed = false; jog_rapier = false; jog_ms = x; jog_up = up;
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
    hw.say("home | row | weave N | bench N | pause | status | clear");
    hw.say("latched   both heddle releases are closed; asked after every power loss");
    hw.say("next a, next b   choose the shed for the next row");
    hw.say("jog shed|down|up|wind MS   jog rapier INCHES");
    hw.say("finger hold | finger off");
    hw.say("set   set NAME VALUE   save");
  }
};

// Runs the real loom_core.h against a simulated loom, including broken wires,
// a lost shuttle, jams and the stop button. Build and run: ./test/run.sh
#include <functional>
#include <string>
#include <vector>
#include "../loom_controller/loom_core.h"

static int fails = 0, checks = 0;
#define CHECK(c, ...) do { checks++; if (!(c)) { fails++; printf("FAIL line %d: ", __LINE__); printf(__VA_ARGS__); puts(""); } } while (0)

struct Sim : Hardware {
  Loom loom{*this};
  uint32_t now = 0;
  float want[3] = {0}, pct[3] = {0};
  double shed_deg = 200, beat = 0, wound = 0, carriage = -20.2, shuttle = -20.2;  // shed A trips at 0, B at 180
  double shed_dps40 = 90; bool coupled = true, power = true, has_b = false;
  bool cut_a = false, cut_top = false, cut_left = false, cut_right = false, jam_beat = false, jam_shed = false;
  double steps = 0, sps = 0; int sdir = 1; bool hold = false;
  std::string log; int beats = 0; bool was_down = false; std::vector<char> sheds;

  void motor(Motor m, float p) override { want[m] = p; if (p == 0) pct[m] = 0; }
  void shuttleMove(long s, float v) override { steps = labs(s); sdir = s > 0 ? 1 : -1; sps = v; }
  void shuttleStop() override { steps = 0; }
  bool shuttleBusy() override { return steps > 0; }
  void shuttleHold(bool on) override { hold = on; }
  void say(const char* t) override { log += t; log += "\n"; }
  void save(const Settings&) override {}

  double phase() const { return fmod(shed_deg, 360); }
  bool atA() const { return phase() < 25; }
  bool atB() const { return phase() >= 180 && phase() < 205; }
  Inputs inputs() const {
    Inputs i{}; i.power = power; i.shed_a = atA() || cut_a; i.has_shed_b = has_b; i.shed_b = atB();
    i.beater_up = beat < 0.05 || cut_top; i.left = shuttle < -20.1 || cut_left; i.right = shuttle > 20.1 || cut_right;
    return i;
  }
  // Open wide enough, and not past dead center (15 deg after each switch point),
  // where the warp could spin the disc on through its freewheel.
  bool shedOpen() const { double p = phase(); return p < 14 || (p > 172 && p < 194); }
  bool quiet() const { return !want[0] && !want[1] && !want[2] && steps <= 0; }
  void step() {
    now++;
    for (int m = 0; m < 3; m++) if (want[m]) { float g = want[m] / RAMP_MS; pct[m] += g; if (fabsf(pct[m]) > fabsf(want[m])) pct[m] = want[m]; }
    bool shuttle_out = fabs(shuttle) < 20.0;
    if (power) {
      CHECK(!(pct[SHED] && shuttle_out), "shed turned with the shuttle in the threads");
      CHECK(!(pct[BEAT] > 0 && shuttle_out), "beater came down on the shuttle");
      CHECK(!(steps > 0 && beat > 0.05), "shuttle moved with the beater down");
      CHECK(!(pct[WIND] && beat > 0.05), "wound on with the beater down");
      if (!jam_shed) shed_deg += shed_dps40 * pct[SHED] / 40 / 1000;
      if (!jam_beat) beat += pct[BEAT] / 40 * 5.0 / 1000;
      if (beat < 0) beat = 0; if (beat > 3.6) beat = 3.6;
      wound += pct[WIND] / 40 * 0.28 / 1000;
      if (steps > 0) {
        double d = sps / 1000; if (d > steps) d = steps; steps -= d;
        if (loom.state == Loom::PASS && fabs(carriage) < 15) CHECK(shedOpen(), "passed the shuttle with the shed at %.0f deg", phase());
        carriage += sdir * d / loom.set.steps_per_in;
        if (carriage > 20.4) carriage = 20.4; if (carriage < -20.4) carriage = -20.4;
        if (coupled) shuttle = carriage;
      }
    }
    bool down = beat > 1; if (down && !was_down) { beats++; sheds.push_back(!shedOpen() ? '?' : phase() < 14 ? 'a' : 'b'); } was_down = down;
    loom.tick(now, inputs());
    if (loom.state == Loom::FAULT || loom.state == Loom::IDLE) CHECK(quiet(), "a motor ran while stopped");
  }
  void type(const char* c) { char b[80]; snprintf(b, sizeof b, "%s", c); loom.command(b); }
  void run(uint32_t ms = 1500000) { uint32_t end = now + ms; do step(); while (loom.moving() && now < end); CHECK(!loom.moving(), "never finished"); }
  void ready() { step(); type("home"); run(); type("set calibrated 1"); type("set bobbin_rows 0"); }
  bool said(const char* t) const { return log.find(t) != std::string::npos; }
};

static void faultCase(const char* name, const char* expect, std::function<void(Sim&)> breakIt, Loom::State when) {
  Sim s; s.ready(); s.type("weave 6");
  int n = 0; while (s.loom.moving() && !(s.loom.state == when && s.loom.rows >= 2 && ++n > 100)) s.step();
  long rows = s.loom.rows; breakIt(s); s.run();
  CHECK(s.loom.state == Loom::FAULT, "%s: no fault", name);
  CHECK(s.said(expect), "%s: said:\n%s", name, s.log.c_str());
  CHECK(!s.loom.homed, "%s: still homed", name);
  CHECK(s.loom.rows <= rows + 1, "%s: kept weaving", name);
}

int main() {
  { Sim s; s.ready(); CHECK(s.loom.homed, "home failed: %s", s.log.c_str());
    s.type("weave 40"); s.run();
    CHECK(s.loom.rows == 40 && s.beats == 40, "rows %ld beats %d\n%s", s.loom.rows, s.beats, s.log.c_str());
    for (size_t i = 0; i < s.sheds.size(); i++) CHECK(s.sheds[i] == (i % 2 ? 'b' : 'a'), "row %zu used shed %c", i, s.sheds[i]);
    CHECK(fabs(s.wound - 5) < 0.6, "wound %.2f in for 5 in of cloth", s.wound); }
  { Sim s; s.has_b = true; s.ready(); s.type("weave 10"); s.run(); CHECK(s.loom.rows == 10, "shed B switch: %s", s.log.c_str()); }
  { Sim s; s.ready(); s.type("weave 60"); // motor slowly loses 15% speed as it warms
    while (s.loom.moving()) { s.step(); if (s.shed_dps40 > 76) s.shed_dps40 -= 0.00005; }
    CHECK(s.loom.rows == 60, "warm motor: %s", s.log.c_str());
    for (char c : s.sheds) CHECK(c != '?', "warm motor missed a shed"); }
  { Sim s; s.ready(); s.type("set bobbin_rows 2"); s.type("weave 5"); s.run();
    CHECK(s.loom.rows == 2 && s.said("Change the bobbin"), "bobbin pause"); s.type("weave 3"); s.run(); CHECK(s.loom.rows == 4, "after refill: %ld", s.loom.rows); }
  { Sim s; s.ready(); s.type("weave 9"); while (s.loom.rows < 2 || s.loom.state != Loom::PASS) s.step(); s.type("pause"); s.run(); CHECK(s.loom.rows == 3 && s.loom.homed, "pause gave %ld rows", s.loom.rows); }

  // Refusals
  { Sim s; s.step(); s.type("weave 5"); CHECK(!s.loom.moving() && s.said("Tune"), "wove untuned"); s.type("row"); CHECK(!s.loom.moving(), "row before home"); }
  { Sim s; s.power = false; s.step(); s.type("home"); CHECK(!s.loom.moving(), "homed without power"); }
  { Sim s; s.shuttle = s.carriage = 0; s.step(); s.type("home"); CHECK(!s.loom.moving(), "homed with the shuttle mid-shed"); s.type("jog down 200"); CHECK(!s.loom.moving(), "jogged beater onto shuttle"); }
  { Sim s; s.ready(); s.type("weave 5"); s.power = false; s.run(); s.power = true; for (int i = 0; i < 5000; i++) s.step(); CHECK(s.quiet() && !s.loom.moving(), "restarted when power came back"); }
  { Sim s; s.step(); s.type("set shuttle_ips nan"); s.type("set beat_down_ms 99999"); s.type("set beat_pct 40x"); CHECK(s.loom.set.shuttle_ips == 6 && s.loom.set.beat_down_ms == 700 && s.loom.set.beat_pct == 40, "took a bad setting"); }

  // Faults part way through weaving
  using L = Loom;
  faultCase("shuttle drops off", "did not arrive", [](Sim& s) { s.coupled = false; }, L::PASS);
  faultCase("shuttle stuck at start", "did not leave its end", [](Sim& s) { s.coupled = false; }, L::SHED_MOVE);
  faultCase("beater jams down", "did not return", [](Sim& s) { s.jam_beat = true; }, L::BEAT_HOLD);
  faultCase("beater cable breaks", "did not leave the top", [](Sim& s) { s.jam_beat = true; }, L::PASS);
  faultCase("shed chain breaks", "Shed", [](Sim& s) { s.jam_shed = true; }, L::PASS);
  faultCase("top switch wire", "did not leave the top", [](Sim& s) { s.cut_top = true; }, L::PASS);
  faultCase("shed switch wire", "Shed", [](Sim& s) { s.cut_a = true; }, L::PASS);
  faultCase("left switch wire", "", [](Sim& s) { s.cut_left = true; }, L::PASS);
  faultCase("right switch wire", "", [](Sim& s) { s.cut_right = true; }, L::PASS);

  // Stop button and '!' in every moving state, then recovery
  for (int st = L::COUNTDOWN; st <= L::WINDING; st++) for (int soft = 0; soft < 2; soft++) {
    Sim s; bool homing = st >= L::HOME_BEATER && st <= L::HOME_TURN;
    if (homing) { s.step(); s.beat = 2; s.step(); s.type("home"); } else { s.ready(); s.type("weave 6"); }
    int n = 0; while (s.loom.moving() && !(s.loom.state == st && ++n > 20)) s.step();
    CHECK(s.loom.state == st, "never reached state %d", st);
    if (soft) s.loom.stopNow(); else s.power = false;
    s.step(); CHECK(s.loom.state == L::FAULT && s.quiet(), "state %d did not stop", st);
    s.power = true; for (int i = 0; i < 3000; i++) s.step(); CHECK(s.quiet(), "state %d moved again", st);
    s.type("weave 3"); CHECK(!s.loom.moving(), "state %d wove after a fault", st);
    s.type("clear"); if (fabs(s.shuttle) < 20.1) { s.shuttle = s.carriage = 20.2; s.step(); }
    s.type("home"); s.run(); CHECK(s.loom.homed, "state %d could not home again: %s", st, s.log.c_str());
    bool mid = st >= L::SHED_MOVE && st <= L::BEAT_UP;
    if (mid) { s.type("row"); CHECK(!s.loom.moving(), "state %d did not ask about the cloth", st); s.type("next b"); }
    long r = s.loom.rows; s.type("row"); s.run(); CHECK(s.loom.rows == r + 1, "state %d could not weave again: %s", st, s.log.c_str());
  }
  printf("%d checks, %d failed\n", checks, fails);
  return fails != 0;
}

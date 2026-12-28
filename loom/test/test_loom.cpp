// Runs the real loom_core.h against a simulated loom, including broken wires,
// a jammed rapier, lost yarn and the stop button. Build and run: ./test/run.sh
#include <functional>
#include <string>
#include <vector>
#include "../loom_controller/loom_core.h"

static int fails = 0, checks = 0;
#define CHECK(c, ...) do { checks++; if (!(c)) { fails++; printf("FAIL line %d: ", __LINE__); printf(__VA_ARGS__); puts(""); } } while (0)

struct Sim : Hardware {
  Loom loom{*this};
  uint32_t now = 0; int on_ms = 0;
  float want[3] = {0}, pct[3] = {0};
  double shed_deg = 200, beat = 0, wound = 0, rapier = 0;  // shed A trips at 0, B at 180
  double shed_dps40 = 90; bool jam_rapier = false, yarn = true, power = true, has_b = false;
  bool cut_a = false, cut_top = false, cut_park = false, cut_reach = false, top_stuck = false, jam_beat = false, jam_shed = false;
  double steps = 0, sps = 0; int sdir = 1; bool hold = false;
  bool bench = false, fing = false, loop = false; std::string log; int beats = 0; bool was_down = false; std::vector<char> sheds;

  void motor(Motor m, float p) override { want[m] = p; if (p == 0) pct[m] = 0; }
  void rapierMove(long s, float v) override { steps = labs(s); sdir = s > 0 ? 1 : -1; sps = v; }
  void rapierStop() override { steps = 0; }
  long rapierLeft() override { return lround(ceil(steps)); }
  void rapierHold(bool on) override { hold = on; }
  void finger(bool on) override {
    // Letting go is only right once the shed has crossed over the loop.
    if (loop && !on && loom.state == Loom::SHED_MOVE) CHECK(shedOpen() && (phase() < 14 ? 'a' : 'b') != sheds.back(), "finger let go before the shed crossed");
    fing = on; if (!on) loop = false;
  }
  void say(const char* t) override { log += t; log += "\n"; }
  void save(const Settings&) override {}

  double phase() const { return fmod(shed_deg, 360); }
  bool atA() const { return phase() < 25; }
  bool atB() const { return phase() >= 180 && phase() < 205; }
  Inputs inputs() const {
    Inputs i{}; i.power = power; i.shed_a = atA() || cut_a; i.has_shed_b = has_b; i.shed_b = atB();
    i.beater_up = (fabs(beat) < 0.05 && !top_stuck) || cut_top; i.parked = rapier < 0.1 || cut_park; i.reached = rapier > 43.8 || cut_reach; i.weft = yarn;
    return i;
  }
  // Open wide enough, and not past dead center (15 deg after each switch point),
  // where the warp pulls the disc onward.
  bool shedOpen() const { double p = phase(); return p < 14 || (p > 172 && p < 194); }
  bool quiet() const { return !want[0] && !want[1] && !want[2] && steps <= 0; }
  void step() {
    now++;
    for (int m = 0; m < 3; m++) if (want[m]) { float g = want[m] / RAMP_MS; pct[m] += g; if (fabsf(pct[m]) > fabsf(want[m])) pct[m] = want[m]; }
    bool in_warp = rapier > 1.5;  // parked tip clears the threads by 1.5 in
    CHECK(want[SHED] >= 0, "shed motor driven backward");
    on_ms = power ? on_ms + 1 : 0;
    if (power && on_ms < 250) CHECK(quiet() && !hold, "a driver was enabled before its capacitors charged");
    if (power) {
      CHECK(!(pct[SHED] && in_warp), "shed turned with the rapier in the threads");
      CHECK(!(pct[BEAT] > 0 && in_warp), "beater came down on the rapier");
      CHECK(!(steps > 0 && fabs(beat) > 0.05), "rapier moved with the beater down");
      CHECK(!(pct[WIND] && fabs(beat) > 0.05), "wound on with the beater down");
      if (!jam_shed) shed_deg += shed_dps40 * pct[SHED] / 40 / 1000;
      if (!jam_beat) beat += pct[BEAT] / 40 * 5.0 / 1000;  // cable drum: below 0 it winds backward and pulls down again
      if (beat < -3.6) beat = -3.6; if (beat > 3.6) beat = 3.6;
      CHECK(beat > -0.4, "unwound past the top and pulled the beater down");
      wound += pct[WIND] / 40 * 0.14 / 1000;
      if (steps > 0) {
        double d = sps / 1000; if (d > steps) d = steps; steps -= d;
        if (loom.state == Loom::RAPIER_IN && rapier > 1.5 && !bench) CHECK(shedOpen(), "rapier went in with the shed at %.0f deg", phase());
        if (sdir > 0 && rapier > 42 && loom.state != Loom::JOG) CHECK(!fing, "rapier ran into the finger");
        if (sdir < 0 && rapier > 43 && loom.state == Loom::RAPIER_OUT) { CHECK(fing, "nothing held the loop"); loop = fing; }
        double was = rapier;
        if (!jam_rapier) rapier += sdir * d / loom.set.steps_per_in;
        if (was < 20 && rapier >= 20) sheds.push_back(!shedOpen() ? '?' : phase() < 14 ? 'a' : 'b');
        if (rapier > 44.3) rapier = 44.3; if (rapier < -0.3) rapier = -0.3;
      }
    }
    if (!jam_beat && (!power || !want[BEAT])) {  // springs lift it: fast with the clutch open, slowly against the motor
      double r = (power ? 2.0 : 8.0) / 1000; beat = fabs(beat) <= r ? 0 : beat - (beat > 0 ? r : -r);
    }
    bool down = beat > 1; if (down && !was_down) { beats++; if (loom.state == Loom::BEAT_DOWN) CHECK(shedOpen() && !fing, "beat too soon"); } was_down = down;
    loom.tick(now, inputs());
    if (loom.state == Loom::FAULT || loom.state == Loom::IDLE) CHECK(quiet(), "a motor ran while stopped");
  }
  void type(const char* c) { char b[80]; snprintf(b, sizeof b, "%s", c); loom.command(b); }
  void run(uint32_t ms = 1500000) { uint32_t end = now + ms; do step(); while (loom.moving() && now < end); CHECK(!loom.moving(), "never finished"); }
  void wake() { for (int i = 0; i < 310; i++) step(); type("latched"); }
  void ready() { wake(); type("home"); run(); type("set calibrated 1"); }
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
  { Sim s; s.ready(); s.type("weave 6"); while (s.loom.rows < 2 || s.loom.state != Loom::RAPIER_IN) s.step();  // yarn runs out
    s.yarn = false; s.run(); int b = s.beats;
    CHECK(s.loom.state == Loom::IDLE && s.said("ran out") && s.rapier < 0.2 && s.loom.rows == 2 && b == 2, "yarn out: %s", s.log.c_str());
    s.type("weave 4"); CHECK(!s.loom.moving(), "wove without asking"); s.type("next a"); s.type("weave 4"); CHECK(!s.loom.moving(), "wove with no yarn");
    s.yarn = true; s.step(); s.type("weave 4"); s.run(); CHECK(s.loom.rows == 6, "after threading: %s", s.log.c_str()); }
  { Sim s; s.rapier = 25; s.beat = 2; s.wake(); s.type("home"); s.run(); CHECK(s.loom.homed && s.rapier < 0.2, "home from mid-shed: %s", s.log.c_str()); }
  { Sim s; s.rapier = 25; s.cut_park = true; s.wake(); s.type("home"); s.run(); CHECK(!s.loom.homed && s.said("did not let go"), "homed on a broken parked switch: %s", s.log.c_str()); }
  { Sim s; s.ready(); s.type("weave 9"); while (s.loom.rows < 2 || s.loom.state != Loom::RAPIER_IN) s.step(); s.type("pause"); s.run(); CHECK(s.loom.rows == 3 && s.loom.homed, "pause gave %ld rows", s.loom.rows); }

  // Bench rig: shed switches unwired (read pressed), beater switch unwired, no home
  { Sim s; s.cut_a = s.cut_top = true; s.wake(); s.bench = true; s.type("bench 5"); s.run();
    CHECK(s.loom.state == Loom::IDLE && s.said("Stroke 5 done") && s.rapier < 0.2 && !s.fing, "bench: %s", s.log.c_str());
    CHECK(s.shed_deg == 200 && s.beats == 0 && s.wound == 0 && !s.loom.homed && s.loom.rows == 0, "bench moved the loom"); }
  { Sim s; s.cut_a = s.cut_top = true; s.rapier = 20; s.wake(); s.bench = true; s.type("bench 9"); while (!s.said("Stroke 2")) s.step();
    s.yarn = false; s.run(); CHECK(s.said("after 2 full") && s.rapier < 0.2, "bench yarn: %s", s.log.c_str()); }
  { Sim s; s.cut_a = s.cut_top = true; s.wake(); s.bench = true; s.type("bench 9"); while (!s.said("Stroke 2")) s.step(); while (s.rapier < 20) s.step();
    s.jam_rapier = true; s.run(); CHECK(s.loom.state == Loom::FAULT, "bench jam"); s.jam_rapier = false; s.type("clear"); s.bench = true; s.type("bench 1"); s.run(); CHECK(s.loom.state == Loom::IDLE, "bench again: %s", s.log.c_str()); }

  // Refusals
  { Sim s; s.wake(); s.type("weave 5"); CHECK(!s.loom.moving() && s.said("Tune"), "wove untuned"); s.type("row"); CHECK(!s.loom.moving(), "row before home"); }
  { Sim s; s.power = false; s.wake(); s.type("home"); CHECK(!s.loom.moving(), "homed without power"); }
  { Sim s; s.rapier = 20; s.wake(); s.type("jog down 200"); CHECK(!s.loom.moving(), "jogged beater onto rapier"); s.type("jog shed 200"); CHECK(!s.loom.moving(), "jogged shed onto rapier"); }
  { Sim s; s.ready(); s.type("weave 5"); s.power = false; s.run(); s.power = true; for (int i = 0; i < 5000; i++) s.step(); CHECK(s.quiet() && !s.loom.moving(), "restarted when power came back"); }
  { Sim s; s.wake(); s.type("set rapier_ips nan"); s.type("set beat_down_ms 99999"); s.type("set beat_pct 40x"); CHECK(s.loom.set.rapier_ips == 8 && s.loom.set.beat_down_ms == 700 && s.loom.set.beat_pct == 40, "took a bad setting"); }

  // The heddle releases must be confirmed after every loss of power, and only with power on
  { Sim s; for (int i = 0; i < 310; i++) s.step(); for (const char* c : {"home", "row", "jog shed 100", "jog down 100"}) { s.type(c); CHECK(!s.loom.moving(), "%s ran unconfirmed", c); }
    s.type("latched"); s.type("home"); s.run(); CHECK(s.loom.homed, "confirmed: %s", s.log.c_str());
    s.power = false; s.step(); s.type("latched"); s.power = true; for (int i = 0; i < 310; i++) s.step();
    s.type("home"); CHECK(!s.loom.moving(), "kept an old confirmation"); }
  { Sim s; s.power = false; for (int i = 0; i < 500; i++) s.step(); s.power = true; for (int i = 0; i < 240; i++) { s.step(); s.type("latched"); s.type("home"); s.type("jog wind 50"); CHECK(!s.loom.moving(), "ran %d ms after reset", i); } }

  // Faults part way through weaving
  using L = Loom;
  for (int w : {L::RAPIER_IN, L::FINGER_ON, L::RAPIER_OUT, L::SHED_MOVE, L::FINGER_OFF, L::BEAT_DOWN}) {
    faultCase("rapier jams", "", [](Sim& s) { s.jam_rapier = true; }, (L::State)w);
    faultCase("parked switch wire", "", [](Sim& s) { s.cut_park = true; }, (L::State)w);
    faultCase("reach switch wire", "", [](Sim& s) { s.cut_reach = true; }, (L::State)w);
  }
  // Parked wire breaks at any point on the way out: the checks in step() catch a beat on the rapier
  for (int k = 0; k < 40; k++) { Sim s; s.ready(); s.type("weave 3"); while (!(s.loom.state == L::RAPIER_OUT && s.rapier < 43 - k)) s.step();
    s.cut_park = true; s.run(); CHECK(s.loom.state == L::FAULT, "parked wire at %d in", 43 - k); }
  faultCase("beater jams down", "did not return", [](Sim& s) { s.jam_beat = true; }, L::BEAT_HOLD);
  faultCase("beater cable breaks", "did not leave the top", [](Sim& s) { s.jam_beat = true; }, L::RAPIER_IN);
  faultCase("shed chain breaks", "Shed", [](Sim& s) { s.jam_shed = true; }, L::RAPIER_IN);
  faultCase("top switch wire", "did not leave the top", [](Sim& s) { s.cut_top = true; }, L::RAPIER_IN);
  faultCase("shed switch wire", "Shed", [](Sim& s) { s.cut_a = true; }, L::RAPIER_IN);

  faultCase("top switch stuck", "did not return", [](Sim& s) { s.top_stuck = true; }, L::BEAT_DOWN);
  { Sim s; s.beat = 2; s.top_stuck = true; s.wake(); s.type("home"); s.run(); CHECK(s.loom.state == L::FAULT, "homed with a stuck top switch"); }
  // Stop, or shield opened, with the beater down: it rises and stays put, or the operator is warned
  for (int soft = 0; soft < 2; soft++) for (int stuck = 0; stuck < 2; stuck++) {
    Sim s; s.ready(); s.type("weave 3"); while (!(s.loom.state == L::BEAT_DOWN && s.beat > 2)) s.step();
    s.jam_beat = stuck; if (soft) s.loom.stopNow(); else s.power = false;
    for (int i = 0; i < 3000; i++) s.step();
    CHECK(stuck ? s.beat > 2 : s.beat == 0, "beater at %.1f", s.beat);
    CHECK(s.said(soft ? "BEATER IS STILL DOWN" : "DID NOT RISE") == !!stuck, "warning %d %d: %s", soft, stuck, s.log.c_str());
    s.power = true; for (int i = 0; i < 3000; i++) s.step(); CHECK(s.quiet() && !s.loom.moving(), "moved when the shield closed");
  }
  { Sim s; s.wake(); s.type("jog up 3000"); CHECK(!s.loom.moving(), "jogged up at the top"); s.beat = 2; s.wake(); s.type("jog up 3000"); s.run(); CHECK(fabs(s.beat) < 0.1, "jog up overran to %.1f", s.beat); }

  // Stop button and '!' in every moving state, then recovery
  for (int st = L::COUNTDOWN; st <= L::WINDING; st++) for (int soft = 0; soft < 2; soft++) {
    Sim s; bool homing = st >= L::HOME_BEATER && st <= L::HOME_TURN;
    if (homing) { s.step(); s.beat = 2; s.rapier = 5; s.wake(); s.type("home"); } else { s.ready(); s.type("weave 6"); }
    int n = 0; while (s.loom.moving() && !(s.loom.state == st && ++n > 0)) s.step();
    CHECK(s.loom.state == st, "never reached state %d", st);
    if (soft) s.loom.stopNow(); else s.power = false;
    s.step(); CHECK(s.loom.state == L::FAULT && s.quiet(), "state %d did not stop", st);
    s.power = true; for (int i = 0; i < 3000; i++) s.step(); CHECK(s.quiet(), "state %d moved again", st);
    s.type("weave 3"); CHECK(!s.loom.moving(), "state %d wove after a fault", st);
    s.type("clear");
    if (!soft) { s.type("home"); CHECK(!s.loom.moving() && s.said("releases latched"), "state %d did not ask about the releases", st); }
    s.type("latched"); s.type("home"); s.run(); CHECK(s.loom.homed, "state %d could not home again: %s", st, s.log.c_str());
    bool mid = st >= L::SHED_MOVE && st <= L::BEAT_UP;
    if (mid) { s.type("row"); CHECK(!s.loom.moving(), "state %d did not ask about the cloth", st); s.type("next b"); }
    long r = s.loom.rows; s.type("row"); s.run(); CHECK(s.loom.rows == r + 1, "state %d could not weave again: %s", st, s.log.c_str());
  }
  printf("%d checks, %d failed\n", checks, fails);
  return fails != 0;
}

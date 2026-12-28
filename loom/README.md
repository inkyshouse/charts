# Loom controller

ESP32 program for the wall loom. Each row goes like this:

1. The rapier carries a loop of yarn through the open shed to the far edge.
2. A servo finger holds the loop there, and the rapier comes back out.
3. The shed crosses over, so the warp grips the yarn.
4. The finger lets go, the beater comes down, and cloth is wound on when due.

Each row is a loop, so it lays **two strands** of yarn.

It has only been run against a simulated loom. It has never run on a real board
or a real loom, so follow the tuning order below.

**The stop circuit is the emergency stop, not this program.** Either red button,
the open shield or the red release bar must cut motor power even if the ESP32 is
hung or unplugged. Press a red button before you put your hands in the loom.

Before you build the frame around it, test the rapier on a bench:
[BENCH_TEST.md](BENCH_TEST.md).

**The beater is meant to rise by itself when power is cut.** Pressing either red
button, or opening the front shield, cuts motor power. That opens the clutch, and
springs lift the beater. Typing `!` stops the motors but leaves the clutch gripping,
so to free a trapped hand, use a red button. If the beater stays down for 2 seconds
after a stop, the program warns you.

**The red buttons and the shield don't release the heddle rods.** The shed motor's
worm gear holds them where they stopped.

- **Hand in front of a raised rod:** pull the red release bar above the shield door.
  It is meant to stop the motors and let both rods fall back toward the wall.
- **Hand behind a rod, or between a lever and its peg: don't pull the bar.** The rod
  would press harder. Hit a red button, open the shield and push the rod forward. If
  it won't move, loosen the warp brake, then cut the warp threads.

**The loom always stops with one rod pulled back under load.** Before you reach in to
thread or mend, keep the shield shut and hands clear, and pull the release bar. Then
unplug the loom. To latch the releases again, loosen the warp brake first, so each
lever can reach its cable.

**The cloth roller isn't guarded**, and it turns by itself while weaving. A stop
doesn't make it let go. To free a hand, press a red button, loosen the warp brake,
then lift the pawl or cut the cloth. Unplug the loom whenever nobody is with it.

Keep shears and cutters for 3/32 in steel cable within reach. The release is
unproven until it passes the full-load test in the build steps.

**Test all four stops before every session.** Two contactors cut the power, and a
welded one is meant to block the next reset, but only testing shows that it does.

**The winding crank turns by itself** while the loom weaves. Take its handle off
before you turn motor power on.

## Load it

- **Arduino IDE:** install the "esp32" boards package, open
  `loom_controller/loom_controller.ino`, choose "ESP32 Dev Module", and upload.
- **PlatformIO:** open this folder and upload.

Then open the Serial Monitor at 115200 baud, with line ending "Newline".

The ESP32 keeps running with the stop button pressed, because its 5 V converter
is fed from before the contactors. Nothing moves until you type a command.

## Wiring it expects

| Signal | GPIO | Notes |
|---|---|---|
| Wind motor speed, direction | 25, 26 | 10 kΩ from each to ground |
| Shed motor speed, direction | 27, 14 | 10 kΩ from each to ground |
| Beater motor speed, direction | 32, 33 | 10 kΩ from each to ground. Its driver must coast, not brake, at zero speed |
| Rapier stepper step, direction, enable | 18, 19, 21 | If the driver's enable works the other way, flip `STEPPER_ON_LEVEL` |
| Shed A, shed B switches | 22, 4 | |
| Beater top switch | 23 | |
| Rapier parked switch | 16 | Pressed by the rapier when fully out |
| Rapier reach switch | 17 | Pressed by the rapier at the far edge |
| Yarn sensor | 34 | Closed while the yarn is taut. Needs 10 kΩ to 3.3 V |
| Finger servo signal | 5 | 5 V supply. It may twitch at power-up |
| Motor power sense | 13 | From the clutch's feed after both contactors, before its fuse, cut down to about 3 V. Never from the drivers' supply |
| Red buttons, shield switch, release bar | none | Two channels to the safety relay, so they work without the program |
| Beater clutch | none | Fed through its own contacts and fuse, never from the ESP32 |

Pins 16 and 17 are not free on ESP32-WROVER boards. Use a WROOM board.

Switches are normally closed, wired from the pin to ground, and open when pressed.

Four things matter when you mount them:

- **The rapier itself must press the parked and reach switches**, not the wheel or
  the motor. The shed and beater move only when the parked switch is pressed.
- **Leave at least 1.5 in between the parked rapier and the first warp thread.**
  Homing pushes the rapier in 1 in to prove that the parked switch works.
- **Set both shed switches to trip about 15° before fully open.** The shed motor
  drives through a fixed cog, never a freewheel, so its worm gear can hold the disc
  when the warp pulls it onward. **Never run it backward.**
- **The stop button doesn't cut the finger servo**, which has its own 5 V supply.
  It moves only during `home`, `row`, `weave`, `bench` and `finger`.

## Commands

| Type | What it does |
|---|---|
| `!` | Stops everything now. No Enter needed |
| `home` | Checks that the springs have raised the beater, pulls the rapier out, tests its switch and finds the shed. Needed after every stop |
| `row` | Weaves one row |
| `weave 20` | Weaves 20 rows |
| `bench 10` | Runs 10 rapier strokes with the finger, and nothing else. **Never with a warp on the loom** |
| `pause` | Stops after the current row |
| `status` | Shows the state and which switches are pressed |
| `latched` | Confirms that both heddle releases are closed. Asked for each time motor power has been off |
| `clear` | Clears a fault once you've fixed it |
| `next a`, `next b` | Chooses the shed for the next row |
| `jog shed 200` | Runs the shed motor for 200 ms. Also `down`, `up`, `wind` |
| `jog rapier -1` | Pulls the rapier 1 in back out. Plus pushes it in |
| `finger hold`, `finger off` | Moves the finger servo |
| `set` | Lists the settings. `set NAME VALUE` changes one, `save` keeps them |

`home`, `row`, `weave` and `bench` wait 3 seconds before anything moves. `jog` and `finger` move at once.

## Tuning, in order

No yarn, guards on, shield closed, crank handle off, one hand on a red button.

1. **Switches.** With motor power off, press each switch by hand and type `status`.
   Check that the right name appears. Unplug a switch: it should read as pressed.
2. **Directions.** Do this before the shed cables are on. Turn motor power on, with
   the rapier fully out. Look at both heddle releases and type `latched`. Then type
   `jog up 100`, `jog down 100`, `jog shed 100`, `jog wind 100` and `jog rapier 1`.
   `down` must lower the beater, and `rapier 1` must go into the shed. If one is
   wrong, change its `FLIP_` line in `config.h`. The shed motor must turn forward
   before you fit its cables.
3. **Beater.** Try `jog down` with more time until the reed reaches the cloth line.
   Set `beat_down_ms` to that. Between tries, `jog up 3000` returns it: it stops by
   itself at the top. Then do these tests, with hands clear. **Don't weave until the
   beater passes all of them:**
   - `jog down` with that time, and press the right red button as it reaches the
     bottom. The beater must rise by itself. Repeat with the left button, by
     opening the shield, and with the release bar.
   - Close the shield. Nothing may move until you press reset and type a command.
   - Unplug the ESP32 with the beater down, then press a red button. It must rise.
4. **Winding.** Mark the roller, type `jog wind 2000`, and measure how much of its
   surface moved. Divide inches by 2 and set `wind_ips`.
5. **Rapier.** If `jog rapier 5` doesn't move 5 in, correct `steps_per_in`. Set
   `stroke_in` to the distance between its two switches. Start with
   `set rapier_ips 2` and speed up only once it runs cleanly.
6. **Finger.** Use `finger hold` and `finger off`, and adjust `finger_hold_us` and
   `finger_off_us` until it holds the loop, and clears the rapier when off.
7. **Home**, then `row` several times. With no yarn, `set weft_check 0` first, and
   set it back to 1 before you thread the loom.
8. Set `rows_per_in` for your yarn, counting each loop as one row. Then `set calibrated 1` and
   `save`. `weave` refuses to run until you do.

For new cloth, `set wound_in 0`.

## What stops it

The program stops all motors and names the cause if:

- motor power goes off, because of a red button, the shield, the release bar or a contactor
- the rapier doesn't leave, doesn't reach a switch, or reaches one too early
- the beater doesn't leave the top or doesn't come back
- the shed takes too long, turns past B, or changes speed by over 20%
- a switch wire breaks (caught within a row or so)

If the yarn breaks or runs out, it pulls the rapier out first and then stops. Press
the stop button, thread it, clear the loose end, and type `next a` or `next b`.

If the program itself hangs for a quarter second, the ESP32 turns the motors off
and restarts. After any stop it stays still until you type `clear` (if it shows a
fault), then `home`.

It can't see a hand, a broken warp thread, or a loop the finger missed. It can't feel
a jammed rapier either: the motor keeps pushing until the stroke's time is up. Watch the
right-hand edge for missed loops.

## Tests

`./test/run.sh` runs the same sequence code against a simulated loom, with
broken wires, jams, lost yarn and a stop in every state.

# Rapier bench test

This tests the unproven part of the loom before you build the frame: can the tape
blade carry a loop of yarn 44 in across, and does the finger hold it every time?

Allow an afternoon. You need the rapier parts, the finger and the electronics, but
no frame, shed or beater. The dimensions come from the design and haven't been
tested on a real one.

**Stop and rethink if it fails part 5 or 6.** Changing the rapier now costs a few
parts. Changing it later could mean cutting up the frame.

## Before you start

- **Wear eye protection and cut-resistant gloves.** A tape blade has sharp edges,
  and it can whip or spring off the wheel when it comes loose.
- **Clamp the wheel stand and the bench board down.** Keep people and pets clear of
  both ends, and keep your face out of line with the blade.
- **Cut motor power with the stop button before you touch anything**, including to
  clear yarn. The blade isn't locked when power is off, so it may still move.
- The stop button doesn't cut the finger servo. Unplug its 5 V to work on it.

## What you need

- 20 in (406) front wheel in a clamped stand, with the 36T sprocket fixed to it
- NEMA 23 stepper with 12T cog, chain, step/dir driver and 24 V supply
- 5/8 in steel measuring-tape blade, long enough for the 44 in stroke plus the wraps
  that anchor it to the rim, with the yarn head on its tip
- A cover or drum around the wheel, so the blade can't spring off it
- Finger and its servo, with a 5 V supply rated for both the servo and the ESP32
- ESP32, two snap switches, the yarn sensor, one 10 kΩ resistor
- A stop button, both contactors, the safety relay, reset button and fuses, wired as they will be on the loom
- A straight board about 6 ft long, clamps, cone of yarn, tension device
- Tape measure, marker, luggage or kitchen scale, string, and a camera

## 1. Set it up

1. Clamp the board level. Mount the wheel so the blade leaves its rim level and
   runs straight along the board.
2. Mark a **start line** where the tip sits when parked. Mark the **finish line**
   43.9 in further on.
3. Mark the cloth edges at 3.3 in and 39.3 in from the start line. The 36 in between
   them stands in for the warp.
4. Fix the parked switch and the reach switch so the **head itself** presses them at
   the start and finish lines.
5. Mount the finger at the finish end, where it can swing into the loop.
6. Set the cone, tension device and yarn sensor at the start end.
7. Leave the space between the cloth edges open, with nothing holding the blade up.

## 2. Wire it

| Part | GPIO |
|---|---|
| Stepper step, direction, enable | 18, 19, 21 |
| Parked switch, reach switch | 16, 17 to ground |
| Yarn sensor | 34 to ground, with 10 kΩ to 3.3 V |
| Finger servo signal | 5 |
| Motor power sense | 13, through the divider |

Leave the shed, beater and winding pins empty. The empty beater pin reads as "at the
top", which is what the bench run needs.

Set the stepper driver to 8 microsteps (1600 steps a turn) and its **lowest**
current. Join all the grounds.

## 3. Check it before the blade moves far

Load the program (see [README.md](README.md)) and open the Serial Monitor.

1. Type `status`. Press each switch by hand and check that it shows. Pull each switch
   wire off: it should read as pressed.
2. Slacken the yarn. `status` should change from `taut` to `SLACK OR MISSING`.
3. Turn on motor power, then press the stop button. `status` must say `power OFF`,
   and you should be able to turn the wheel by hand. **Don't go on until this works.**
4. Type `set rapier_ips 2`.
5. With the head parked, type `jog rapier 1`. It must move toward the finish line. If
   it goes the other way, stop and change `FLIP_RAPIER` in `config.h`.
6. Type `jog rapier 5` and measure. If it isn't 5 in, multiply `steps_per_in` by 5 and
   divide by the distance you measured. `set` that, then `jog rapier -5`, then
   `jog rapier -1`.
7. Type `finger hold` and `finger off`. Adjust `finger_hold_us` and `finger_off_us`
   until it swings clear of the head when off.
8. Type `save`.

If the motor buzzes or slips, raise its current one step at a time, up to the motor's
rating.

## 4. Run the blade with no yarn

1. Type `set weft_check 0`.
2. Type `bench 1`, with a hand on the stop button. After 3 seconds it tests the parked
   switch, crosses, swings the finger, comes back, waits 2 seconds, and lets go.
3. Film a crossing from the side. Measure how far the tip droops at full reach, and how
   far it wanders sideways.
4. During a slow crossing, press the stop button. Everything but the finger must stop,
   and stay stopped when you press reset. Type `clear` before the next run.
5. Rest a weighted cardboard box in the blade's path and run `bench 1`. The program
   can't feel a jam: the motor keeps pushing or skipping until the stroke's time is up
   (about 25 seconds at this speed), then it reports a fault. The push should be weak
   enough not to kink the blade. If it isn't, lower the motor current. Press the stop
   button at any time. Then remove the box and type `clear`.
6. Run `bench 20`.

**Pass:** 20 strokes with no fault, and the tip returns to the same mark within 1/8 in.
If it creeps, the tape is slipping on the rim or the motor is losing steps.

## 5. Find how small an opening it can cross

The loom has to open the warp wider than the blade needs, all the way across.

1. Stretch two strings above the blade's path and two below, between the cloth edges.
2. Run `bench 5`, then move the strings closer and repeat until the head touches one.
3. Write down the smallest opening it crossed 5 times without touching.

**Pass:** the shed opening at the rapier, measured on the finished 3D model, is at
least 1/4 in bigger than that.

## 6. Carry the yarn

1. Turn motor power off. Thread the yarn from the cone through the tension device, the
   sensor and the eye in the head. **Tie its end down** near the start.
2. Set the tension as light as you can while the sensor still reads `taut`.
3. Type `set weft_check 1`, then `bench 1`.
4. In the 2-second pause, look at the finger: it should hold a loop with two strands
   running back to the start.
5. Turn motor power off to clear the loose yarn, then on again for the next run. With
   no warp to hold it, yarn builds up, so clear it every few strokes.
6. Run `bench 5` until you've done 20 strokes, and count the missed loops.
7. Raise the speed: `set rapier_ips 4`, then 6, then 8. Do 20 strokes at each.
8. At the fastest speed with no misses, do 100 strokes in batches.
9. Repeat 20 strokes with each kind of yarn you plan to use.

**Pass:** 100 strokes in a row with no missed loop, no fault and no frayed yarn.

Even a perfect 100 only shows that the miss rate is probably under 3 in 100. A 36 in
long cloth at 8 rows an inch is 288 rows, so keep watching the finger edge on the loom.

## 7. Check it stops when it should

Do each at `set rapier_ips 2`, then type `clear` if it shows a fault.

| Do this | It should |
|---|---|
| Cut the yarn during a crossing | Pull the rapier back, then stop |
| Pull off the parked switch wire, then `bench 1` | Stop within about 1 in |
| Pull off the reach switch wire, then `bench 1` | Stop at once |
| Type `!` during a crossing | Stop at once |
| Unplug the ESP32's USB and 5 V during a crossing | Stop, and stay still when it's plugged back in |

**Pass:** all five. Don't mount the rapier on the loom until they do.

## Write down

| Result | Yours |
|---|---|
| `steps_per_in` | |
| Actual stroke, start line to finish line | |
| Tip droop and sideways wander at full reach | |
| Smallest opening it crossed | |
| Fastest speed with no misses | |
| Missed loops out of 100 | |
| Yarn and tension used | |
| Finger settings, off and hold | |

## If it doesn't work

| Problem | Try |
|---|---|
| Tip droops or buckles | Curved side of the blade facing the other way, a lighter head, a wider or stiffer blade, a slower speed |
| Tape slips on the rim | A firmer anchor at the rim, one more wrap |
| Motor stalls | More current up to its rating, a slower speed, a check for a tight chain |
| Finger misses the loop | Move the reach switch so the head goes a little further past the finger, longer `finger_ms` |
| Loop pulls off the finger | Less yarn tension, or a small hook on the finger tip |
| Yarn frays | Smooth the eye, and keep the yarn off the blade's edges |
| Sensor trips with good yarn | A lighter sensor lever, or slightly more tension |

Send me the results table and I'll adjust the design and the program to match.

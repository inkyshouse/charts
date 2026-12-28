# Loom controller

ESP32 program for the wall loom. For each row it opens the shed, passes the
shuttle, checks that it arrived, beats, and winds on cloth when some is due.

It has only been run against a simulated loom. It has never run on a real board
or a real loom, so follow the tuning order below.

**The red button and its relay are the emergency stop, not this program.** Press
the button before you put your hands in the loom. The button must cut motor power
even if the ESP32 is hung or unplugged.

## Load it

- **Arduino IDE:** install the "esp32" boards package, open
  `loom_controller/loom_controller.ino`, choose "ESP32 Dev Module", and upload.
- **PlatformIO:** open this folder and upload.

Then open the Serial Monitor at 115200 baud, with line ending "Newline".

The ESP32 keeps running with the stop button pressed, because its 5 V converter
is fed from before the relay. Nothing moves until you type a command.

## Wiring it expects

| Signal | GPIO | Notes |
|---|---|---|
| Wind motor speed, direction | 25, 26 | 10 kΩ from each to ground |
| Shed motor speed, direction | 27, 14 | 10 kΩ from each to ground |
| Beater motor speed, direction | 32, 33 | 10 kΩ from each to ground |
| Shuttle stepper step, direction, enable | 18, 19, 21 | Enable is active low |
| Shed A switch | 22 | |
| Beater top switch | 23 | |
| Shuttle left, right switches | 16, 17 | |
| Motor power sense | 13 | From the relay output, divided down to 3.3 V |
| Shed B switch (recommended) | 4 | Then set `PIN_SW_SHED_B = 4` in `config.h` |

Pins 16 and 17 are not free on ESP32-WROVER boards. Use a WROOM board.

Switches are normally closed, wired from the pin to ground, and open when pressed.

Three things matter when you mount them:

- **Shuttle switches must be pressed by the shuttle itself, not its carriage.**
  Otherwise the program can't tell that the shuttle fell off, and the beater
  comes down on it.
- **Set the shed A switch to trip about 15° before harness A is fully open.** The
  shed motor drives through a freewheel. Past the fully open point, the pull of the
  warp can spin the disc on and close the shed.
- **Shed B is found by timing** unless you fit the extra switch. Fit it if you can.

## Commands

| Type | What it does |
|---|---|
| `!` | Stops everything now. No Enter needed |
| `home` | Finds the beater and shed positions. Needed after every stop |
| `row` | Weaves one row |
| `weave 20` | Weaves 20 rows |
| `pause` | Stops after the current row |
| `status` | Shows the state and which switches are pressed |
| `clear` | Clears a fault once you've fixed it |
| `next a`, `next b` | Chooses the shed for the next row |
| `jog shed 200` | Runs the shed motor for 200 ms. Also `down`, `up`, `wind` |
| `jog shuttle -1` | Moves the shuttle 1 in left |
| `set` | Lists the settings. `set NAME VALUE` changes one, `save` keeps them |

`home`, `row` and `weave` wait 3 seconds before anything moves. `jog` moves at once.

## Tuning, in order

No yarn, guards on, one hand on the red button.

1. **Switches.** With motor power off, press each switch by hand and type `status`.
   Check that the right name appears. Unplug a switch: it should read as pressed.
2. **Directions.** Turn motor power on. Put the shuttle at one end. Type
   `jog up 100`, `jog down 100`, `jog shed 100`, `jog wind 100` and
   `jog shuttle 1` (`-1` from the right end). `down` must lower the beater, and
   `shuttle 1` must go right. If one is wrong, change its `FLIP_` line in `config.h`.
3. **Beater.** Try `jog down` with more time until the reed reaches the cloth line.
   Set `beat_down_ms` to that.
4. **Winding.** Mark the roller, type `jog wind 2000`, and measure how much of its
   surface moved. Divide inches by 2 and set `wind_ips`.
5. **Shuttle.** Set `travel_in` to the distance between the two switches. If
   `jog shuttle 5` doesn't move 5 in, correct `steps_per_in`.
6. **Home**, then `row` several times with no yarn, then with yarn.
7. Set `rows_per_in` and `bobbin_rows` for your yarn. Then `set calibrated 1` and
   `save`. `weave` refuses to run until you do.

For new cloth, `set wound_in 0`.

## What stops it

The program stops all motors and names the cause if:

- motor power goes off
- the shuttle doesn't leave, arrives too early, or doesn't arrive
- the beater doesn't leave the top or doesn't come back
- the shed takes too long, turns past B, or changes speed by over 20%
- a switch wire breaks (caught within a row or so)

If the program itself hangs for a quarter second, the ESP32 turns the motors off
and restarts. After any stop it stays still until you type `clear` (if it shows a
fault), then `home`.

It can't see a broken thread, an empty bobbin, a hand, or a shuttle that is
pressing the switch but caught in the warp.

## Tests

`./test/run.sh` runs the same sequence code against a simulated loom, with
broken wires, jams, a dropped shuttle and a stop in every state.

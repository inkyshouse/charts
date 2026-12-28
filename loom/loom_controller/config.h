// Pins and fixed facts about the loom. Tunable numbers are in loom_core.h
// (struct Settings) and can be changed over USB without recompiling.
#pragma once

// Outputs. Each needs a 10k resistor to ground so motors stay off at start-up.
constexpr int PIN_WIND_SPEED = 25, PIN_WIND_DIR = 26;
constexpr int PIN_SHED_SPEED = 27, PIN_SHED_DIR = 14;  // 14 flickers at boot: direction only
constexpr int PIN_BEAT_SPEED = 32, PIN_BEAT_DIR = 33;
constexpr int PIN_STEP = 18, PIN_STEP_DIR = 19, PIN_STEP_ENABLE = 21;
constexpr bool STEPPER_ON_LEVEL = false;  // level that turns the driver on; flip if yours is the opposite

// Switches: normally closed, wired from pin to ground. They open when pressed,
// so a broken wire reads as "pressed" and the program catches it.
constexpr int PIN_SW_SHED_A = 22;
constexpr int PIN_SW_BEATER_UP = 23;
constexpr int PIN_SW_PARKED = 16;  // pressed by the rapier itself when fully out
constexpr int PIN_SW_REACH = 17;   // pressed by the rapier's tip at the far edge
constexpr int PIN_SW_SHED_B = 4;   // -1 if not fitted: shed B is then found by timing
constexpr int PIN_FINGER = 5;      // signal of the 5 V servo that holds the loop at the far edge
// Yarn sensor: contact closed while the yarn is taut. Pin 34 has no pull-up of
// its own, so it needs a 10k resistor to 3.3 V.
constexpr int PIN_WEFT = 34;

// High while both stop contactors are closed. Taken from the clutch's feed, never
// from the drivers' supply, whose capacitors stay charged after a stop.
constexpr int PIN_MOTOR_POWER = 13;

// Set to true if a motor turns the wrong way (or swap its two motor wires).
// Check the shed motor before its cables are on: it must only ever run forward.
constexpr bool FLIP_WIND = false, FLIP_SHED = false, FLIP_BEAT = false, FLIP_RAPIER = false;

constexpr int PWM_HZ = 18000;
constexpr unsigned DEBOUNCE_MS = 5;

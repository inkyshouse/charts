// Pins and fixed facts about the loom. Tunable numbers are in loom_core.h
// (struct Settings) and can be changed over USB without recompiling.
#pragma once

// Outputs. Each needs a 10k resistor to ground so motors stay off at start-up.
constexpr int PIN_WIND_SPEED = 25, PIN_WIND_DIR = 26;
constexpr int PIN_SHED_SPEED = 27, PIN_SHED_DIR = 14;  // 14 flickers at boot: direction only
constexpr int PIN_BEAT_SPEED = 32, PIN_BEAT_DIR = 33;
constexpr int PIN_STEP = 18, PIN_STEP_DIR = 19, PIN_STEP_ENABLE = 21;  // enable is active low

// Switches: normally closed, wired from pin to ground. They open when pressed,
// so a broken wire reads as "pressed" and the program catches it.
constexpr int PIN_SW_SHED_A = 22;
constexpr int PIN_SW_BEATER_UP = 23;
constexpr int PIN_SW_LEFT = 16;   // must be pressed by the SHUTTLE, not its carriage
constexpr int PIN_SW_RIGHT = 17;  // must be pressed by the SHUTTLE, not its carriage
// Recommended extra switch for shed B. Set to 4 once fitted; -1 means not fitted.
constexpr int PIN_SW_SHED_B = -1;

// High while the stop relay is letting 24 V reach the motors (divider to 3.3 V).
constexpr int PIN_MOTOR_POWER = 13;

// Set to true if a motor turns the wrong way (or swap its two motor wires).
constexpr bool FLIP_WIND = false, FLIP_SHED = false, FLIP_BEAT = false, FLIP_SHUTTLE = false;

constexpr int PWM_HZ = 18000;
constexpr unsigned DEBOUNCE_MS = 5;

# DrainGuard Bench Rig — Uno Firmware Build Guide

Firmware: `firmware/uno/drainguard_uno.ino`
Target board: Arduino Uno (Tinkercad simulation now, real Uno later).

Note: **Tinkercad simulates the potentiometer, not water.** The pot stands in
for a flow sensor; turning it sweeps the simulated flow from 0 to 100 L/min.

## Tinkercad part list

Add these in the Tinkercad Circuits editor:

- Arduino Uno R3
- LCD 16x2 I2C (library: **LiquidCrystal_I2C**, I2C address 0x27)
- Potentiometer (250 kohm or any value; wiper to A0)
- Pushbutton (momentary)
- RGB LED (4-pin, common cathode)
- 3x resistor 220 ohm (RGB channels)
- DC hobby motor (PUMP-01 stand-in) with NPN transistor (2N2222 or TIP120) and diode 1N4007 (flyback)
- Relay module (PUMP-03 stand-in, logic input on D10)
- LED + 220 ohm on D13 is optional (the onboard LED already shows the heartbeat)

Library used in the sketch: **LiquidCrystal_I2C** (for the LCD 16x2 I2C).

## Wiring table

| Signal | Uno pin | Note |
|---|---|---|
| Flow stand-in pot | A0 | maps 0..1023 -> 0.0..100.0 L/min |
| LCD SDA / SCL | A4 / A5 | I2C |
| Confirm button | D2 | INPUT_PULLUP, active low, 30 ms debounce |
| RGB red / green / blue | D3 / D5 / D6 | PWM, 220 ohm each |
| PUMP-01 driver | D9 | PWM, TIP120/2N2222 + 1N4007 flyback |
| PUMP-03 relay | D10 | digital, relay IN |
| Telemetry heartbeat | D13 | onboard LED, pulses on each serial line |

## Build order

1. Place the Uno and power-rail it out (5V / GND rails on the breadboard).
2. Wire the potentiometer: outer legs to 5V and GND, wiper to A0.
3. Wire the LCD 16x2 I2C: VCC->5V, GND->GND, SDA->A4, SCL->A5.
4. Wire the confirm button between D2 and GND (the sketch uses INPUT_PULLUP, no resistor needed).
5. Wire the RGB LED common cathode to GND; red/green/blue legs through 220 ohm resistors to D3/D5/D6.
6. Wire PUMP-01: D9 through 1 kohm to the transistor base, collector to the motor, emitter to GND, motor other leg to 5V, 1N4007 across the motor (stripe toward 5V).
7. Wire PUMP-03 relay module: IN->D10, VCC->5V, GND->GND.
8. Paste `drainguard_uno.ino` into the Tinkercad code editor and start the simulation.
9. Open the serial monitor (9600 baud); one JSON telemetry line appears every 5 seconds.

## Pot sweep — all four stages

Turn the pot and watch LCD line 2, the RGB LED, the motor, and the serial monitor.

| Stage | Pot position | Flow | Expected serial line |
|---|---|---|---|
| Healthy | ~90% | ~90.0 L/min | `{"t_ms":5000,"flow_lpm":90.0,"band":"healthy","deficit_pct":10,"pump01_pct":92,"pump03":0,"confirmed":0}` |
| Minor | ~72% | ~72.4 L/min | `{"t_ms":10000,"flow_lpm":72.4,"band":"minor","deficit_pct":27.6,"pump01_pct":79,"pump03":0,"confirmed":0}` |
| Major | ~50% | ~50.0 L/min | `{"t_ms":15000,"flow_lpm":50.0,"band":"major","deficit_pct":50,"pump01_pct":62,"pump03":0,"confirmed":0}` |
| Critical (after pressing confirm) | ~25% | ~25.0 L/min | `{"t_ms":20000,"flow_lpm":25.0,"band":"critical","deficit_pct":75,"pump01_pct":42,"pump03":1,"confirmed":1}` |

Expected behavior per stage:

- **Healthy**: RGB solid green, PUMP-01 fast, LCD line 2 `HEALTHY P3:OFF`, PUMP-03 latch cleared.
- **Minor**: RGB yellow, motor slightly slower, LCD line 2 `MINOR P3:OFF`.
- **Major**: RGB orange, LCD line 2 `MAJOR P3:OFF`.
- **Critical**: RGB blinking red at 2 Hz, LCD line 2 `DEPLOY PUMP-03?`. Press the confirm button: LCD switches to `CRITICAL P3:ON`, the relay on D10 latches ON, and the next serial line shows `"pump03":1,"confirmed":1`. Sweep back to healthy for a full tick and the latch clears.

`t_ms` values above are illustrative (they are `millis()` at print time); pot-percentage positions are approximate since the pot-to-flow mapping is linear over 0..1023.

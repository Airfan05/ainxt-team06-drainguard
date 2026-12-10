# Phase 1 brief — Tinkercad bench rig for DrainGuard

Owner: WorkBuddy. Reviewer: OpenBot (evidence only, no self-reported passes).

## Outcome

A bench rig that reads a flow signal, classifies it with DrainGuard's own bands, drives PUMP-01 and a
confirm-gated PUMP-03, shows the result on an LCD/LED, and streams the same reading into the running
backend so the existing dashboard shows it. Buildable in Tinkercad today, and the same sketch runs on
a real Uno later.

## Non-goals

- No real pump control in software. PUMP-03 fires only from the physical confirm button on the rig.
- No backend behaviour change. No new alert rule. No change to `Monitor`.
- Do not touch `tests/test_flow_profile.py::test_real_smtp_boundary_captures_stage_subjects_and_evidence`.
  It is a known pre-existing flake in both `starttls` and `ssl`. Report the suite count as-is.

## Decisions already made (do not re-open)

- Bands are the backend's, not new ones: `>=80 healthy`, `>=60 minor`, `>=40 major`, `<40 critical`,
  expected flow 100.0 L/min, deficit = `(100 - flow) / 100 * 100` rounded to 2 dp.
- LCD is I2C (frees pins, exists in Tinkercad as "LCD 16x2 I2C", address 0x27).
- Pin map is fixed:

| Signal | Uno pin | Note |
|---|---|---|
| Flow stand-in pot | A0 | maps 0..1023 -> 0.0..100.0 L/min |
| LCD SDA / SCL | A4 / A5 | I2C |
| Confirm button | D2 | INPUT_PULLUP, active low, 30 ms debounce |
| RGB red / green / blue | D3 / D5 / D6 | PWM, 220 ohm each |
| PUMP-01 driver | D9 | PWM, TIP120/2N2222 + 1N4007 flyback |
| PUMP-03 relay | D10 | digital, relay IN |
| Telemetry heartbeat | D13 | onboard LED, pulses on each serial line |

- Bench telemetry enters the backend as `source="synthetic"`, `simulation_profile=null`,
  `asset_id="PUMP-01"`, `pump_status="running"`, `sensor_status="ok"`. Nothing is labelled physical:
  a potentiometer is not a flow sensor.

## Deliverable 1 — `firmware/uno/drainguard_uno.ino`

- Sample A0 eight times per tick, average, map to `flow_lpm`.
- Classify with the bands above; keep the four thresholds as named constants
  (`FLOW_HEALTHY_MIN`, `FLOW_MINOR_MIN`, `FLOW_MAJOR_MIN`) so the parity check can read them.
- PUMP-01 speed follows flow (`map(flow, 0, 100, 60, 255)`), so turning the pot down visibly slows it.
- PUMP-03 latches on only when band is `critical` **and** the button was pressed since entering it.
  Clears after one full healthy tick. Until pressed, LCD line 2 reads `DEPLOY PUMP-03?`.
- LCD line 1: `Flow 72.4 L/min`; line 2: band and pump-03 state.
- RGB: green healthy, yellow minor, orange major, red critical (blink 2 Hz on critical).
- Every 5 s print one JSON line, nothing else on serial:

```
{"t_ms":12345,"flow_lpm":72.4,"band":"minor","deficit_pct":27.6,"pump01_pct":72,"pump03":0,"confirmed":0}
```

## Deliverable 2 — `firmware/README.md`

Tinkercad part list with the exact library names, the wiring table above, step-by-step build order,
the pot sweep that reproduces all four stages, and the expected serial output for each stage.
State plainly that Tinkercad simulates the pot, not water.

## Deliverable 3 — `firmware/bridge.py`

Two modes, stdlib only:

- `--port COM5` reads serial lines (pyserial if present; otherwise print a clear message and exit 2).
- `--replay <file.jsonl>` reads captured lines, so the bridge is testable with no hardware.

Each line becomes one `POST /api/v1/telemetry` with `X-Ingest-Key` from `--key` or `DRAINGUARD_INGEST_KEY`:
`message_id = "bench-" + t_ms`, `timestamp = now UTC`, `discharge_lpm = flow_lpm`,
`inflow_lpm = null`, `water_level_m/speed_pct/static_head_m/power_kw/current_a = null`.
Skip a malformed line with a one-line warning, never crash. Exit 1 if a POST fails.

## Deliverable 4 — checks

- `tests/test_bench_bridge.py`:
  - a four-band fixture posted through the mapper produces the expected `discharge_lpm` and the
    backend's `classify_flow` agrees with the firmware's `band` for every sample (this is what
    proves the firmware bands match the product, not a copy of a table);
  - malformed line skipped, valid line after it still posts;
  - `confirmed`/`pump03` never change the alert path: assert the mapper sets no source other than
    `synthetic`.
- `verify/bench-constants.py`: parse the three threshold constants out of the `.ino` and compare to
  `backend/flow_profile.py`; exit 1 with a diff on drift.

## Deliverable 5 — `.claude/skills/verify-drainguard-bench/SKILL.md`

What to run, in order, what a pass looks like, and what can only be checked in Tinkercad
(sketch compiles, motor spins, LCD text, button latch). No claim of a passed gate without the
command output.

## Acceptance (must all hold)

1. `pytest tests/test_bench_bridge.py -q` — green, no skips.
2. `python verify/bench-constants.py` — exit 0.
3. `pytest -q` — no new failures beyond the two known SMTP flakes.
4. `frontend` untouched.

Report the command output, not a summary of it.

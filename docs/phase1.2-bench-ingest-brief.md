# Phase 1.2 brief — let bench telemetry actually reach the dashboard

Reviewer finding: `firmware/bridge.py` builds `pump_status="running"` with null level/speed/head, and
`Telemetry.validate_running` rejects it:

```
422 value_error: Running equipment requires water level, speed, static head and discharge flow.
```

So the rig can run and the bridge can post, but nothing lands. Phase 1 is not done until a real POST
succeeds and the dashboard shows the reading.

## Outcome

A bench reading appears on the dashboard as its own labelled source, and never raises an alert.

## Decisions (do not re-open)

- A potentiometer is not a pump. Add `source="bench"` — do not fake `water_level_m`, `speed_pct` or
  `static_head_m` to satisfy the validator.
- Bench carries only what the rig measures: `discharge_lpm`, optional `power_kw`. Everything else null.
- Bench **never** raises an alert and never emails. It is a live number on screen, not an incident.
- Existing `synthetic` and `physical` behaviour must not change by one byte of output.

## Changes

1. `backend/schemas.py`
   - `source: Literal["synthetic", "physical", "bench"]`.
   - `validate_running`: when `source == "bench"`, require only `discharge_lpm` and
     `pump_status in {"running", "off"}`; skip the level/speed/head requirement. Keep every other
     rule as is, and reject `simulation_profile` or `support_for` on bench.
2. `backend/flow_profile.py`
   - `evaluate_flow` gains a bench branch: compute `deficit_pct` against 100.0, `status =
     classify_flow(discharge_lpm)`, `energy_wh_per_l = None` when `power_kw` is None, and a
     recommendation that says "Bench rig reading; advisory, no plant control."
   - Do not touch the synthetic/physical branch.
3. Alert path: a bench sample must not reach `Monitor`. Gate it where samples are ingested, and add
   a test that proves no alert and no email is produced by a critical bench reading.
4. `frontend/app/page.tsx`: show the source as `bench` wherever `source` is displayed (same pattern
   the UI already uses for synthetic). No new page, no new component.
5. `firmware/bridge.py`: `"source": "bench"`. Nothing else changes.
6. Tests:
   - `tests/test_bench_bridge.py`: the built payload passes `Telemetry(**payload)` — schema
     acceptance is the assertion that was missing.
   - New: a critical bench reading stores telemetry, produces no alert, sends no mail.
   - New: `synthetic` still rejects a missing level (the old rule still holds), so the relaxation is
     scoped, not global.

## Acceptance

1. `pytest tests/test_bench_bridge.py -q` — green.
2. A live POST of one bridge payload to a running backend returns 200, and `/api/v1/snapshot`
   shows PUMP-01 at that `discharge_lpm`. Paste both responses.
3. `pytest -q` — no new failures beyond the two known SMTP flakes.
4. `npm run build` in `frontend` — clean.

Paste the command output. A summary is not evidence.

---
name: verify-drainguard-bench
description: Runbook for verifying the DrainGuard bench rig (Uno firmware, bench bridge, backend thresholds) before claiming a pass.
---

# Verify DrainGuard Bench Rig

Run these commands in order from the repo root. Never claim a passed gate without pasting the actual command output.

## 1. Bench bridge tests

```
pytest tests/test_bench_bridge.py -q
```

Pass: green, no skips.

## 2. Firmware/backend threshold drift check

```
python verify/bench-constants.py
```

Pass: exit 0 with a single `MATCH:` line naming all three matched values (`FLOW_HEALTHY_MIN`, `FLOW_MINOR_MIN`, `FLOW_MAJOR_MIN`). Exit 1 means the `.ino` is missing, a constant is absent, or firmware values drifted from `backend/flow_profile.py` `classify_flow` — read the printed diff and fix before proceeding.

## 3. Full suite

```
pytest -q
```

Pass: no new failures beyond the two known pre-existing SMTP flakes in `tests/test_flow_profile.py::test_real_smtp_boundary_captures_stage_subjects_and_evidence` (starttls and ssl parametrizations). Report the suite count as-is. Never touch that test.

## Tinkercad-only checks

These cannot be verified from the repo; confirm them in Tinkercad:

- Sketch compiles.
- Motor spins and slows with the pot.
- LCD text shows `Flow .. L/min` and `DEPLOY PUMP-03?`.
- Confirm button latches PUMP-03 deployment.
- RGB colors per stage, with 2 Hz blink on critical.

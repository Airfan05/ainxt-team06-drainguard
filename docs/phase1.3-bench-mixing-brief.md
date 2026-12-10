# Phase 1.3 brief — bench must coexist with the simulator

Reviewer finding: on the backend the user actually runs (simulator posting `synthetic`), a bench
sample is refused:

```
409 {"detail": "Do not mix synthetic and physical data"}
```

`backend/main.py` compares the last sample's `source` to the new one and refuses on any difference.
Your 200 was against a fresh, empty process, so the rig only works when nothing else is feeding the
port. That is not usable.

## Decision

The guard exists to keep `physical` apart from simulated data. A potentiometer is not physical.
Restrict the refusal to the physical boundary only:

- `physical` may not follow `synthetic` or `bench`, and vice versa (both directions stay 409).
- `synthetic` and `bench` may interleave. Latest sample wins the snapshot, which is the behaviour a
  demo needs: turn the pot, see the bench number; stop, and the simulator's next tick takes over.

## Changes

1. `backend/main.py`: compare `(prev == "physical") != (t.source == "physical")` instead of
   `prev != t.source`. Keep the 409 and update its message to say "physical and simulated".
2. Tests in `tests/test_bench_ingest.py`:
   - synthetic then bench → 200, snapshot shows the bench flow and `source: "bench"`.
   - bench then synthetic → 200.
   - synthetic then physical → 409, and physical then synthetic → 409 (the original guard still holds).
   - a critical bench sample raises no alert and sends no mail (keep the existing assertion).

## Acceptance

1. `pytest tests/test_bench_ingest.py tests/test_bench_bridge.py -q` — green.
2. Against the running stack on 8002 **with the simulator active**: POST one bench payload → 200,
   then `GET /api/v1/snapshot` shows PUMP-01 with `source: "bench"` and the posted flow. Paste both.
3. `pytest -q` — no new failures beyond the two known SMTP flakes.

# Brief — unusual-pattern detector (IsolationForest, annotation only)

Outcome: the asset card and the assistant say "unusual operating pattern" for an
asset whose behaviour is unlike its own recent history, and nothing else in the
system changes.

## Non-goals

- It never raises, suppresses, dims or renumbers an alert. `Monitor` is untouched.
- It never writes a control command.
- It does not replace the RandomForest severity path or the flow bands.
- Do not touch `tests/test_flow_profile.py::test_real_smtp_boundary_*` (already
  fixed) and do not weaken any existing test.

## Model (backend/anomaly.py, new)

- `sklearn.ensemble.IsolationForest` (scikit-learn 1.8 is installed), one model
  per asset, fitted only on that asset's stored telemetry.
- Features per sample, all from stored rows:
  1. `deficit_pct` — (100 - discharge) / 100 * 100.
  2. `power_per_flow` — `power_kw * 1000 / discharge_lpm` (Wh per L); skip the
     sample when discharge <= 0 or power is None.
  3. `level_speed_coupling` — `water_level_m * speed_pct`; skip when either is None.
- Fit on the most recent `WARMUP = 60` usable samples, recentred with a rolling
  median so slow drift is not automatically flagged.
- `contamination="auto"`, `random_state=7`, `n_estimators=100`.

## Cold start, same honesty as forecast.py

- Fewer than `WARMUP` usable samples → return `None` and a reason
  `"warming up: N of 60 samples"`. Never a score from a half-warm model.
- Refit at most once every 60 s per asset, cached in memory. No fit per request.
- If scikit-learn is missing or the fit raises → `None` with the reason; the card
  shows nothing rather than a number.

## Output

Snapshot gains, per asset:

```
"unusual": {
  "score": -0.12,            # IsolationForest decision_function of the newest sample
  "flagged": true,           # score < 0
  "drivers": ["power_per_flow"],
  "n": 60,
  "basis": "IsolationForest over the last 60 usable samples"
} | null,
"unusual_reason": "warming up: 12 of 60 samples" | null
```

- `drivers` names at most two features whose current value is furthest from the
  window median in units of the window's median absolute deviation.
- Only `flagged: true` produces any wording. A non-flagged score stays a number.

## Wiring

1. `backend/anomaly.py` — model, features, cold start, cache.
2. `backend/main.py` — in `snapshot()`, for each asset, attach `unusual` and
   `unusual_reason` from the stored series. Do not touch the alert path.
3. `backend/chat.py` — add `unusual` and `unusual_reason` to `ASSET_FIELDS` so the
   assistant sees them, and one SYSTEM line: an unusual pattern is an observation,
   never a severity, and never a reason to raise urgency.
4. `frontend/app/page.tsx` — one line in the advisory card near the forecast line:
   "Unusual operating pattern (power-per-flow). Observation only." Only when
   `flagged`. Nothing when null.
5. `tests/test_anomaly.py` — cold start returns None + reason; a stable series
   gives a low score and no flag; one sample far outside the window is flagged;
   `drivers` names the injected feature; a fit error degrades to None; and a
   regression test proving `Monitor.observe` output is identical with the detector
   enabled.

## Acceptance

1. `pytest tests/test_anomaly.py -q` — green.
2. `pytest -q` — green (280 existing tests stay green).
3. `npm run build` in `frontend` — clean.
4. Live proof: on a running backend, post 60 normal samples then 3 samples with
   inflated power, and show `GET /api/v1/snapshot` returning `flagged: true` for
   that asset with `drivers` naming `power_per_flow`. Paste the JSON.
5. Paste the command output, not a summary.

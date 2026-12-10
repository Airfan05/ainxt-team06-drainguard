# DrainGuard — AI + 5G Integration Upgrade Plan

Status: proposed
Repo: `C:\Users\DJ\Drainage`
Baseline: 193 tests passing, backend on 8001, dashboard on 3000, no 5G, ML bypassed by the demo profile.

## Scope

Two things the current build does not do, and the plan to make them real:

1. **5G as a live camera path** — a camera on site showing the current pump, carried over a
   transport whose health is measured, not asserted.
2. **AI as an evidence loop** — persisted telemetry, detection lead time, degradation forecast,
   multi-turn assistant, and a gateway that survives the link dropping.

## Non-goals

- No pump control, ever. Everything stays advisory.
- No cloud dependency, no new SaaS, no auth overhaul.
- No model training pipeline, no deep learning, no GPU.
- No video recording or long-term video retention (only per-alert stills).
- No claim of "5G" without a measured number or an operator-declared path label behind it.

## Honesty rules (apply to every phase)

| Rule | Meaning |
|---|---|
| R1 | A number shown in the UI must come from a measurement in this run, never a constant. |
| R2 | `network_verified` means "the uplink was measured recently", not "5G is present". |
| R3 | The path label is operator-declared (`DRAINGUARD_LINK_LABEL`); the UI prints it beside the measurement, never alone. |
| R4 | The LLM never creates, suppresses, escalates or re-numbers an alert. Forecasting never creates an alert. |
| R5 | Every synthetic value is labelled synthetic in the API response and on screen. |

## Current state (evidence)

| Fact | Location |
|---|---|
| Telemetry is in-memory only, 500 rows/asset, lost on restart | `backend/main.py:125` |
| Dedupe set `seen` is in-memory, so a restart re-accepts replays | `backend/main.py:127,133` |
| Demo profile bypasses the RandomForest with a fixed 100 LPM expectation | `backend/flow_profile.py:47`, `backend/main.py:126` |
| `network_verified` is a hardcoded `False` | `backend/main.py:446` |
| Gateway is a one-shot POST with no retry or buffer | `5g-gateway/send.py:57` |
| Chat is stateless, one global 20/min bucket | `backend/chat.py:198,231` |
| Advisor note sees one alert row, no history | `backend/llm.py:154` |
| Remote inspection card states no link is represented | `frontend/app/page.tsx:2061` |
| No accuracy, precision or lead-time metric exists anywhere | — |

## Target architecture

```
 camera (phone/RTSP)                    IoT sensors / simulator
        |  frames (JPEG or WebRTC)              |  samples
        v                                       v
 /api/v1/camera/frame  <-- 5G uplink -->  5g-gateway/durable.py
        |                                  spool -> retry -> POST
        |                                       |
        +----------------> FastAPI (8001) <------+
                              |
        +---------------------+---------------------+
        |                     |                     |
  telemetry table      lead-time + forecast   Monitor (unchanged rules)
        |                     |                     |
        +--------> snapshot / metrics / UI <--- alerts + stills
                              |
                        LLM (note, multi-turn chat)
```

Design rule that keeps this safe: **the alert path stays exactly as it is.** Storage, metrics,
forecast, camera and chat are observers hanging off the same ingest point. If every new module
fails, alerts and email still work.

## Decisions taken

| # | Decision | Rationale |
|---|---|---|
| D1 | `message_id` becomes the telemetry primary key, `INSERT OR IGNORE` | Gives durable idempotency across restarts and across gateway retries, replacing the in-memory set |
| D2 | Persist all accepted samples, tagged `source` + `simulation_profile` | One table, filter at query time; never mixes physical and demo rows silently |
| D3 | Lead-time thresholds are config, default detect 15% / breach 40% | 15% matches the model's own deviation threshold; 40% matches the README advisory window |
| D4 | Detection lead time is computed from the stored series, not from a timer | Recomputable, testable, and survives a restart |
| D5 | Ground truth (`onset_s`, `seed`) is posted by the simulator into a `runs` row | Only the simulator knows when wear starts; the backend must record it, not infer it |
| D6 | Forecast = Theil-Sen slope on deficit, no new dependency | ~15 lines, robust to noise, explainable to a judge |
| D7 | Forecast and lead time never feed `Monitor.advance()` | Prevents a regression from paging someone |
| D8 | Gateway is a local HTTP proxy with a disk spool, stdlib only | Simulator is unchanged, and killing the uplink is a one-command test |
| D9 | Camera tier 1 is JPEG frames over HTTP, no WebRTC | Works today with zero new deps; the 5G value is uplink measurement, not protocol |
| D10 | WebRTC is tier 2 and optional | `aiortc`/`av` on Windows is a build risk that must not block the demo |
| D11 | Per-alert stills only, no video archive | Evidence without storage and privacy cost |

## Phase map

```
P0 telemetry store ──> P1 query API ──> P4 lead time ──> P5 forecast
  │                                        ^
  └──> P2 link health ──> P3 gateway ──────┘
                                  │
                                  └──> P7 camera ──> P8 evidence
P6 multi-turn chat (independent, depends on nothing)
```

Each phase ends in a state that can be demoed on its own. P0, P2, P6 are safe to ship in any order.

---

## P0 — Durable telemetry and idempotency

**Goal.** Every accepted sample is on disk, and a replay after a restart cannot be counted twice.

**Why first.** Every later phase (lead time, forecast, gateway proof, camera association) reads
history. Today history dies with the process.

**Changes**

- `backend/store.py`
  - Add to `SCHEMA`:
    ```
    telemetry(message_id PK, asset_id, ts, source, simulation_profile,
              pump_status, sensor_status, discharge_lpm, inflow_lpm,
              power_kw, current_a, deficit_pct, expected_flow_lpm,
              energy_wh_per_l, received_at)
    ```
    plus index `(asset_id, ts)`.
  - `insert_telemetry(row) -> bool` using `INSERT OR IGNORE`, returns `rowcount == 1`.
  - `telemetry_series(asset_id, since=None, limit=2000)`.
  - `telemetry_since(asset_id) -> ts | None` for boot hydration.
  - `prune_telemetry(keep_days)` called once at boot and before each insert of a new day.
- `backend/main.py`
  - `add()` persists first, and uses the insert result as the dedupe decision.
  - Drop the in-memory `seen` set; keep `history` as a bounded cache hydrated from the last 500
    rows per asset at startup.
  - Retention: `DRAINGUARD_TELEMETRY_KEEP_DAYS`, default 7.
- `tests/test_telemetry_store.py` (new).

**API.** No change. `/api/v1/snapshot` and `/history` behave identically.

**Verification**

1. `pytest tests/test_telemetry_store.py -q` — insert, duplicate, prune, series ordering.
2. Restart proof: post 5 samples, restart the process, re-post sample 3, assert
   `{"duplicate": true}` and exactly 5 rows.
3. `pytest -q` stays at 193 + N green.

**Done when.** Telemetry survives a restart, duplicates are rejected by the database, and the
full suite is green.

**Risk.** SQLite write amplification at 5 s cadence is trivial (<1 row/s), but pruning must run
outside the ingest lock. Mitigation: batch prune on a 1-hour timer, not per insert.

---

## P1 — Telemetry query API

**Goal.** The series is readable, so metrics and the UI stop depending on the RAM cache.

**Changes**

- `GET /api/v1/assets/{asset_id}/telemetry?since=<iso>&limit=<n>` → `{asset_id, count, points[]}`.
  Limit 1..5000, default 500, newest last.
- `/api/v1/assets/{asset_id}/history` becomes a thin adapter over the same query
  (keeps the existing UI working, no breaking change).
- 404 for an unknown asset, 422 for a bad limit, empty list (not 404) for a known asset with no
  rows in the window.

**Tests.** Route contract, filter correctness, limit bounds, adapter equality with the old shape.

**Done when.** `curl .../telemetry?limit=10` returns real stored points after a restart.

---

## P2 — Measured link health

**Goal.** Replace `network_verified: false` with a measurement, and give the UI a real number to
show next to the camera.

**Changes**

- `backend/link.py` (new, ~80 lines): ring buffer of samples, `observe(ts, rtt_ms, ok, bytes)`,
  `summary()` → `{state, p50_ms, p95_ms, jitter_ms, loss_pct, kbps, samples, last_at}`.
  State = `up` when the last 5 attempts succeeded, `degraded` when loss > 10% or p95 > 500 ms,
  else `down`.
- `POST /api/v1/link` (ingest key required): `{ts, attempt_ms, ok, bytes, path_label}`.
  `path_label` is stored but never trusted as evidence; it is displayed as declared.
- `GET /api/v1/link` → current summary.
- `backend/schemas.py`: `LinkSample` model, `extra="forbid"`, bounded ranges.
- `iot_simulator/live.py`: wrap each `post()` in a monotonic timer; every tick, post one link
  sample per asset batch. On `OSError`, post `ok: false`.
- `backend/main.py`: snapshot gains `link` and `link_label`; `network_verified` becomes
  `link.state == "up"` (R2), keeping the key so the UI does not break.
- `frontend/app/page.tsx`: remote card shows p50 / jitter / loss / kbps and the declared label;
  copy becomes "measured path" — it only says 5G when `DRAINGUARD_LINK_LABEL` says so.
- `.env.example`: `DRAINGUARD_LINK_LABEL` (e.g. `5G lab CPE`, `wifi`).

**Verification**

1. Unit: percentile/jitter/loss maths against a fixed sample list (exact expected values).
2. Live: simulator + backend on loopback → `state: up`, p50 present.
3. Stop the backend for 30 s while the simulator runs → `ok: false` samples arrive, then
   `state: down` and `network_verified: false`. Restart → `up` again.
4. `pytest -q` green.

**Done when.** The card's numbers move when the transport actually degrades.

**Risk.** Loopback latency (~1 ms) is not representative. Mitigation: the card labels the
measured path, so a 1 ms number on loopback reads as a loopback number, not a 5G result.

---

## P3 — Store-and-forward gateway

**Goal.** A link drop loses nothing, and reconnecting delivers the backlog in order with no
duplicates.

**Changes**

- `5g-gateway/durable.py` (new):
  - `http.server.ThreadingHTTPServer` on `127.0.0.1:8005`, route `POST /api/v1/telemetry`.
  - Validate with the same `Telemetry` model before spooling (refuse junk at the edge, not later).
  - Write `spool/<ts_ns>_<message_id>.json` atomically (temp + `os.replace`).
  - One flusher thread: oldest-first, `POST` upstream with `X-Ingest-Key`, delete on 2xx or on
    `duplicate: true`; exponential backoff 0.5 s → 30 s on failure; stop walking a batch on the
    first failure so order is preserved.
  - `GET /status` → `{queued, sent, failed, oldest_age_s, upstream, last_error}`.
  - Bounded spool (`DRAINGUARD_SPOOL_MAX_MB`, default 256) with backpressure: refuse new samples
    with 503 rather than silently drop, so the simulator logs a real failure.
- `iot_simulator/live.py`: no change; point `--url` at the gateway.
- `start.ps1`: `-Gateway` starts the gateway and points the simulator at it.
- `tests/test_gateway.py` (new) with a fake upstream.

**Verification**

1. Unit: upstream fails 3 times then succeeds → all payloads delivered once, in timestamp order.
2. Unit: duplicate response → file deleted, not retried forever.
3. Unit: spool cap → 503, nothing lost that was accepted.
4. Chaos, the headline proof: start backend + gateway + simulator; stop the backend for 60 s;
   restart it; assert (a) `GET /status` queued drains to 0, (b) telemetry rows for the window are
   contiguous at the 5 s cadence, (c) `SELECT COUNT(*) = COUNT(DISTINCT message_id)`.

**Done when.** The 60 s outage is invisible in the data.

**Risk.** Windows Firewall will prompt on first bind. Mitigation: bind loopback only; document the
prompt in the phase notes.

---

## P4 — Detection lead time

**Goal.** Replace "we alert after 3 bad samples" with a number: *detected 42 s before the 40%
breach*, plus what was available from onset.

**Changes**

- `runs` table: `run_id, asset_id, profile, seed, onset_s, started_at, ended_at`.
- `POST /api/v1/demo/run` (ingest key): `{run_id, asset_id, profile, seed, onset_s, started_at}`.
  `POST /api/v1/demo/run/{run_id}/end`.
- `backend/leadtime.py` (new): given a series + run, find `t_detect` = first sample with
  `deficit_pct >= DRAINGUARD_LEAD_DETECT_PCT` (default 15) and `t_breach` = first sample with
  `deficit_pct >= DRAINGUARD_LEAD_BREACH_PCT` (default 40). Return
  `{onset_at, detect_at, breach_at, detect_lead_s, total_lead_s, samples_between, reached_breach}`.
- `GET /api/v1/metrics/lead-time?asset_id=&run_id=` → the above plus a list of past runs.
- `iot_simulator/live.py`: on start (legacy profile only, `--run-id` optional), POST the run with
  its seed and real onset seconds; end it on exit.
- `frontend/app/page.tsx`: one line on the advisory card —
  "Detected 42 s before the 40% breach (12 samples); 71 s of warning from onset."
- `tests/test_leadtime.py` (new).

**Verification**

1. Synthetic series with known crossing points → exact lead seconds, no float drift
   (compare rounded to the sample cadence).
2. No run row → `null` fields, endpoint still 200 (it must not break the dashboard).
3. Never reached breach → `reached_breach: false`, lead reported as `>=` remaining window.
4. Live run of `--seed 7 --onset 20 --profile legacy` → one run row, one metric row, plausible
   lead time (positive, less than the wear window).

**Done when.** The dashboard states a lead time that a third party can recompute from the stored
series.

**Risk.** The `flow-demo` profile bypasses the model entirely, so its "lead time" is a stage
transition, not a detection. Mitigation: the endpoint returns `profile` and the UI labels flow-demo
runs as stage timing, not detection.

---

## P5 — Degradation forecast

**Goal.** Answer "when will it fail", not just "is it bad now".

**Changes**

- `backend/forecast.py` (new, no deps):
  - Input: deficit series for one asset, minimum 8 samples, window of the last 40.
  - Theil-Sen slope (median of pairwise slopes) in %/min from the sample timestamps.
  - ETA to `DRAINGUARD_LEAD_BREACH_PCT` and to `failure_deficit_pct` (60).
  - Confidence from residual spread: report ETA as a range, and `n`.
  - Refuse (`null`) when: slope <= 0, fewer than 8 samples, the series spans < 2 minutes, or the
    deficit dropped more than 20 points in the window (a repair happened, history is not a
    single trend).
- `/api/v1/snapshot`: each asset gains
  `forecast: {slope_pct_per_min, eta_breach_min, eta_breach_min_low, eta_breach_min_high, n, basis}`.
- UI: a forecast row on the asset card, and it feeds the assistant context (P6) as advisory text.
- `tests/test_forecast.py` (new).

**Verification**

1. Exact linear series → ETA matches the arithmetic within one cadence.
2. Noisy flat series → `null`, not a huge ETA.
3. Recovery step in the window → `null`.
4. Long plateau at 0 deficit → `null`.
5. Regression guard: assert `Monitor.observe()` output is identical with and without forecast
   enabled (D7 as a test).

**Done when.** A rising deficit produces a stable ETA range, and nothing in the alert path moved.

**Risk.** Extrapolating a nonlinear wear curve (the simulator's final 6-tick collapse) will
under-predict the failure. Mitigation: the range is widened by residual spread and the base rate
of the collapse is stated in the UI copy as "linear extrapolation".

---

## P6 — Multi-turn assistant

**Goal.** Follow-up questions work, without weakening the existing guards.

**Changes**

- `ChatRequest` gains `history: list[ChatTurn]`, max 6 turns, each max 400 chars, roles limited to
  `user`/`assistant`.
- `backend/chat.py`
  - Validate and normalize history with the same `check_question` rules for `user` turns and the
    same `scrub_reply` rules for `assistant` turns; refuse on any violation rather than silently
    trimming.
  - Build: one system message, one context block, then the validated turns, then the new question.
  - Budget: total prompt chars capped (`MAX_CONTEXT` + `MAX_HISTORY` = 9000); drop the oldest
    turns first, never the context or the current question.
  - Rate limit: keyed bucket (`X-Client-Id`, else `request.client.host`), 20/min per key, plus a
    global 60/min ceiling so one client cannot lock everyone out.
- `frontend/app/page.tsx`: send the last 6 `chatTurns`; add a `Clear` control; show a
  "context was trimmed" hint when the server reports it.
- `tests/test_chat.py`: add history cases; keep every existing guard test intact.

**Verification**

1. Two-turn conversation where turn 2 says "and how soon?" → the model receives turn 1.
2. Injection inside `history` (role user) is refused with 400.
3. 7 turns → oldest dropped, request still succeeds.
4. Two clients: one at its limit does not 429 the other.
5. All 202 existing chat tests still pass unchanged.

**Done when.** A follow-up question is answered in context, and no existing refusal case regressed.

**Risk.** Longer prompts cost more and can drift. Mitigation: 6 turns, 400 chars, deterministic
budget trimming, and the existing "under 120 words" output rule stays.

---

## P7 — Live camera inspection (the 5G path)

**Goal.** The Remote inspection card shows the actual pump, live, with the real uplink measured
beside it — and an alert carries a still of the moment it fired.

### P7a — JPEG frame path (no new dependencies, ship first)

- `backend/camera.py` (new):
  - `POST /api/v1/camera/frame` (ingest key): JSON `{asset_id, captured_at, jpeg_b64}`.
    Caps: 400 KB decoded, `image/jpeg` magic bytes checked, 1 asset per request, reject on size
    before decoding.
  - Keep the latest frame per asset in RAM (one image, not a history), plus
    `{captured_at, bytes, fps}` measured from arrivals.
  - `GET /api/v1/camera/latest?asset_id=` → `image/jpeg` with `Cache-Control: no-store`,
    `X-Captured-At`; 404 with a plain body when there is no fresh frame (> 15 s = stale).
  - `GET /api/v1/camera/link` → derived kbps and frame rate, for the 5G number.
- `frontend/app/camera/page.tsx` (new): `getUserMedia({video:{width:1280,height:720}})`, draw to a
  canvas at 4 fps, `toBlob('image/jpeg', 0.7)`, POST with the key held in memory only (entered on
  the page, never stored). This page is how a phone becomes the 5G camera.
- `frontend/app/page.tsx`: the remote card renders `<img src="/api/v1/camera/latest?asset_id=...&t=<n>">`
  polled at 1 Hz, with overlay: captured-at clock, measured fps, kbps, and the `link` summary from
  P2. Empty state: "No camera attached."
- `next.config.ts`: verify the existing `/api/v1/:path*` rewrite covers the JPEG response; if the
  image route fights the proxy, call `/api/v1/camera/latest` through the same origin and confirm
  content-type pass-through in the browser.
- `.env.example`: `DRAINGUARD_CAMERA_KEY` (separate from ingest, so a camera compromise is not an
  ingest compromise), `DRAINGUARD_CAMERA_MAX_FPS`.

**Security.** Separate key, size cap before decode, magic-byte check, one frame held in RAM,
`no-store`, no public relay, CSP unchanged (`'self'` only). The camera page is a capture tool, not
a server.

### P7b — Alert stills (the AI↔camera link)

- `Monitor._raise()` gains an optional `snapshot_ref`. If a frame newer than 10 s exists, save it
  to `data/frames/<alert_id>.jpg` and store the ref on the alert row.
- `GET /api/v1/alerts/{id}/snapshot` → the JPEG, 404 when absent.
- Alert inbox shows a thumbnail; the operator note and the mail body reference "a still was
  attached at alert time" (no image in email, keeps SMTP simple).
- `data/frames` is pruned with the same retention as telemetry; `DRAINGUARD_FRAME_KEEP_DAYS`.

### P7c — WebRTC (optional, only if P7a is already green)

- Option 1: MediaMTX binary, RTSP/WHIP in, WebRTC out, dashboard plays `<video>`.
- Option 2: `aiortc` + `av` (flag: Windows wheels, ffmpeg runtime).
- Either way: LAN-only ICE, no STUN/TURN, and the connection stats (`inbound-rtp` bitrate,
  jitter, packetsLost) feed the same link card, because that is the only honest 5G evidence.
- Do not start P7c before P7a is demoed. It must be possible to ship without it.

**Verification**

1. Frame endpoint: missing key 401, oversized body 413, non-JPEG 415, valid frame 200.
2. Latest endpoint: 404 before any frame; 200 with bytes after; 404 again after 15 s of silence.
3. Browser: open `/camera` on a phone, open the dashboard, frame appears within 2 s; kbps and fps
   in the card are non-zero and move.
4. Kill the camera → card shows the stale state within 15 s, never a frozen image presented as live.
5. Alert stills: fire a `flow_critical` alert with a live camera → JPEG exists, thumbnail renders,
   404 for an alert raised with no camera.
6. `next build` clean, `pytest -q` green.

**Done when.** A judge can see the pump and the measured uplink at the same time, and an alert
shows what the pump looked like when it fired.

**Risk.** "5G" remains operator-declared. Mitigation is R3 plus the measured transport numbers; do
not print "5G" in the card without `DRAINGUARD_LINK_LABEL` set by the operator, and never as a
standalone badge.

---

## P8 — Evidence bundle and demo

**Goal.** One command proves P0–P7 against a real running stack, and the docs match the build.

**Changes**

- `verify/upgrade.py` (new): starts nothing; assumes the stack from `start.ps1 -Gateway`. Asserts:
  telemetry persisted and deduped, `/link` summary sane, gateway drained after an induced 20 s
  outage, lead-time metric plausible, forecast present on a rising series, multi-turn follow-up
  answered, camera frame round-trip and stale expiry. Writes
  `.workbuddy-ai/local/upgrade-evidence.json`.
- `verify/ui.mjs` (existing): add the remote card and camera states.
- `README.md`: rewrite `Prototype Limitations` — remove "5G planned", state exactly what is
  measured, what is declared, and what is still simulated. Add the camera page to setup.
- `.env.example`: every new variable, with a one-line meaning each.
- `start.ps1`: `-Gateway` and `-NoSimulator` options.

**Done when**

- `pytest -q` green (193 + new).
- `node verify/flow-ui.mjs` green.
- `python verify/upgrade.py` → `{"result": "PASS", ...}` with real numbers in the evidence file.
- README claims contain no unmeasured number and no unqualified "5G".

---

## Acceptance matrix

| Claim on the slide | Proven by | Phase |
|---|---|---|
| "We keep every sample" | restart + duplicate test | P0 |
| "The link is measured, not assumed" | p50/jitter/loss on the card | P2 |
| "A link drop loses nothing" | 60 s outage → contiguous rows | P3 |
| "Detected N s before the breach" | `/metrics/lead-time` + recomputable series | P4 |
| "Forecasts time to failure" | ETA range from stored series | P5 |
| "Follow-up questions work" | two-turn transcript | P6 |
| "Live view of the pump" | camera frame on the dashboard | P7a |
| "Alert carries a still" | JPEG on the alert row | P7b |
| "The model cannot change the plant" | unchanged alert path, D7 regression test | all |

## Demo script (90 s)

1. Dashboard up, three pumps, one alert inbox item. (10 s)
2. Start the camera page on the phone, card fills, say the measured kbps and RTT out loud. (15 s)
3. Pin `major`, then `critical`; the alert appears with a still of the pump. (20 s)
4. Link card: cut the camera or the uplink, state turns `down`, throughput stops. (10 s)
5. Gateway panel: `queued` climbs, restore, drains to 0, no gaps. (15 s)
6. Advisory card: "detected 42 s before the 40% breach; reaching 60% in ~12 min (±3)". (10 s)
7. Assistant: "which first?" then "and how soon?" — follow-up answered in context. (10 s)

## Risk register

| Risk | Impact | Mitigation |
|---|---|---|
| Camera page on a phone needs the laptop reachable on the LAN | Demo blocker | Same LAN, fixed IP or hostname, test 30 min before |
| Windows Firewall prompt on 8005 / 8001 | Demo blocker | Bind loopback for the gateway, pre-allow 8001 |
| Loopback latency misread as 5G evidence | Credibility | R3 label; never print 5G without the declared label |
| Forecast under-predicts the final collapse | Wrong ETA | Report a range, say "linear extrapolation" |
| `data/frames` growth | Disk | Shared retention, prune at boot |
| Gateway spool grows during a long outage | Disk | 256 MB cap with 503 backpressure, `/status` visible |
| WebRTC build failure on Windows | Schedule | P7c is optional and last |
| Prompt growth in multi-turn | Cost, drift | 6 turns, 400 chars, deterministic trim |

## Open questions

1. Camera hardware: phone browser, USB webcam on the laptop, or an IP/RTSP camera? Phone is
   assumed by P7a; an RTSP camera changes P7a's capture page into a small ingest process.
2. Real 5G modem or CPE available, or is the label operator-declared for the demo?
3. Is the demo allowed to keep the hardcoded `flow-demo` stage profile on stage, or should the
   legacy ML profile be the default so the RandomForest is visibly scoring? (P4 works for both,
   but the lead-time wording differs.)

## Order and effort

| Phase | Effort | Depends on | Demoable alone |
|---|---|---|---|
| P0 | 3–4 h | — | yes |
| P1 | 1 h | P0 | yes |
| P2 | 2–3 h | — | yes |
| P3 | 4–5 h | P0, P2 | yes |
| P4 | 3–4 h | P0, P1 | yes |
| P5 | 3–4 h | P0, P1 | yes |
| P6 | 2–3 h | — | yes |
| P7a / P7b | 4–5 h / 2 h | P2, P0 | yes |
| P7c | 6–10 h | P7a | optional |
| P8 | 2–3 h | all | — |

Critical path: P0 → P1 → P4 → P5 → P8. P2 → P3 and P7a can run in parallel with it.

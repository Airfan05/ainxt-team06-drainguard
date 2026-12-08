# DrainGuard live alerting plan

Fork: `Airfan05/ainxt-team06-drainguard` (upstream `QatwolffPretty/...` untouched).
Working copy: `C:\Users\DJ\Projects\drainguard-fork`.

## Goal

A live loop that produces a new telemetry sample every 5 seconds, makes the
existing model judge it, and raises an alert only when the judgement is
sustained and attributable to the equipment. Each genuine alert lands in a
dashboard inbox and sends one email to a recipient configured in the dashboard.

## What exists today

- `ai_engine/model.py` holds a RandomForest trained on a closed-form synthetic
  pump curve and `evaluate()` labels the newest sample: `healthy`, `watch`,
  `maintenance`, `capacity_exceeded`, `standby`, `off`, `unknown`.
- `backend/main.py` keeps 500 rows per asset in RAM and exposes snapshot and
  history. Nothing is persisted. Ingest is disabled unless `MODE=gateway`.
- The dashboard polls `/api/v1/snapshot` every 5 s.

## The gap the user is asking to close

`evaluate()` is a per-sample opinion. It has no memory of what it already
reported, no notion of a transient spike, and no way to tell "the pump is
dying" from "the model was handed an unmodellable operating point". Sending
that straight to email would page a human every 5 seconds during a wobble.

The harness is the missing layer: a per-asset state machine that turns
opinions into confirmed events, and a delivery gate that decides whether an
event earns an email.

## Architecture

```
iot_simulator/live.py            new process, one sample / 5 s, POST /api/v1/telemetry
        |
backend/main.py                  ingest -> Store.add -> Monitor.observe
        |                                         |
backend/store.py                 new: SQLite rows + alerts + settings, WAL, one lock
        |                                         |
ai_engine/model.py               evaluate() unchanged
        |
backend/alerts.py                new: AlertPolicy (pure) + Monitor (state) + AlertStore
        |
backend/mailer.py                new: SMTP sender on a worker thread, bounded queue
        |
GET /api/v1/alerts               inbox
PUT /api/v1/settings             recipient
POST /api/v1/alerts/{id}/ack     acknowledge
POST /api/v1/alerts/test         prove the mail path
```

Four new modules, each one job. `main.py` keeps routing only. No dependency is
added; `sqlite3`, `smtplib` and `email` are stdlib.

## Alert policy

Per asset and per kind, a state machine: `normal -> pending(n) -> firing ->
clearing(m) -> normal`.

A sample qualifies when the model's status is alert-worthy for that kind.
`pending` needs `confirm_samples` consecutive qualifying samples before it
fires. `firing` needs `clear_samples` consecutive non-qualifying samples before
it clears. A transient that never reaches the confirm count is counted and
discarded, which is the whole point.

| Kind | Trigger | Severity |
|---|---|---|
| `equipment_degraded` | `maintenance` status with deficit under the failure line | warning |
| `equipment_failed` | deficit at or above 60 %, or actual flow under 5 % of predicted | critical |
| `equipment_stopped` | previous sample running, this one `off` | critical |
| `sensor_fault` | `sensor_status != ok` while the pump is running | warning |
| `telemetry_stale` | no accepted sample for `STALE_SECONDS` while running | warning (inbox only) |

Never alert on `capacity_exceeded`, `standby`, `off` from a cold start, or
`unknown` caused by an out-of-domain operating point. Those are either expected
states or data the model was never trained to judge.

Delivery gate. The inbox row is always written. The email is suppressed when
the same asset and kind fired inside `ALERT_COOLDOWN_S`, and the row records
why. A clear followed by a fresh confirmation counts as new and mails again.

Defaults, all env-overridable: confirm 3, clear 6, cooldown 300 s, failure
line 60 %.

State lives in SQLite so a restart does not page anyone twice.

## API

`GET /api/v1/alerts?limit=50` returns `{alerts, unread, policy}`.
Alert shape: `{id, asset_id, kind, severity, status, deficit_pct,
expected_flow_lpm, actual_flow_lpm, message, source, raised_at, acked_at,
email: {state, to, error}}`.

`POST /api/v1/alerts/{id}/ack` returns the updated row or 404.
`GET /api/v1/settings` returns `{alert_email, email_enabled, smtp_configured}`.
`PUT /api/v1/settings` accepts `{alert_email, email_enabled}`.
`POST /api/v1/alerts/test` returns `{state, to, error}`.

`MODE=live` allows ingest and keeps replay available. Both sources are
`synthetic`, so the source-mixing guard still protects physical data.

## Simulator

`python -m iot_simulator.live --interval 5`. Three pumps. PUMP-01 begins
healthy and starts wearing at a random onset, losing about 1.2 % of predicted
flow per tick. PUMP-02 stays healthy as a control. PUMP-03 is standby. Sensor
glitches are injected at low probability. `--seed` makes a run reproducible for
tests. All values stay inside the model domain, because an out-of-domain sample
is correctly unmodellable and would never alert.

## Dashboard

New `Inbox` item in the existing sidebar with an unread count. Panel lists
alerts newest first: asset, kind, severity chip, deficit, time, acknowledge
button, and a footer state when the email was suppressed. The Settings view
gains the recipient address, an email enable switch, and a send-test button
that reports the SMTP result.

## Verification

1. Policy unit tests, no clock and no network: transient filtered, confirm
   count respected, cooldown suppresses the second email, clear then refire
   mails again, out-of-domain never fires, stale fires once.
2. API tests through `TestClient` with a temp database: ingest three
   deterioration samples, expect exactly one alert, ack it, round-trip
   settings.
3. Live run: uvicorn on 8001 in `live` mode, simulator at 1 s for speed, a
   local SMTP sink on 1025. Assert one inbox row and one captured message whose
   subject names the asset and kind.
4. `next build`, then the inbox rendered against the live backend.
5. Codex peer review of the diff.

## Decisions taken without waiting

- Base the fork's dashboard on the uncommitted sidebar UI from the source
  checkout. The fork's committed page is 9.7 KB with no sidebar, so there is
  nowhere to put an inbox otherwise.
- SQLite, not JSON, because the inbox must survive a restart.
- Email credentials stay in the environment, never in the dashboard database.
  The dashboard configures the recipient only.
- No escalation on unacknowledged alerts. One alert, one mail, one cooldown.
- `telemetry_stale` is inbox-only. A stale pipeline is visible by the dashboard
  itself freezing.

## Open questions for the user

1. Which mailbox sends the mail, and is an app password available? Gmail needs
   an app password, not the account password. Until it is supplied the code
   path runs against a local SMTP sink and real sends stay `skipped`.
2. Does a sensor fault deserve an email, or only the inbox? Current answer:
   inbox only would hide the most common silent failure, so it mails.
3. Should the 5 s tick represent real seconds or compressed simulated minutes?
   Current answer: real seconds, with the simulator's wear rate tuned to the
   tick so a demo reaches a fault inside a few minutes.

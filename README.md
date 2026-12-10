# DrainGuard

### AI & 5G-Enabled Predictive Drainage Intelligence

![AI NXT](https://img.shields.io/badge/AI_NXT-2026-0891B2)
![Team](https://img.shields.io/badge/TEAM-06-111827)
![Challenge](https://img.shields.io/badge/CHALLENGE-04-0891B2)
![Status](https://img.shields.io/badge/STATUS-PROTOTYPE-orange)

> Detect deterioration. Prevent inundation.

## Overview

A running pump is not necessarily a healthy pump.

DrainGuard is an AI and 5G-enabled predictive
maintenance platform designed to detect progressive
drainage pump deterioration before it contributes
to equipment failure and operational disruption.

Developed for AI NXT 2026, Challenge 04:
Resilient Infrastructure and Equipment.

## Problem Statement

Conventional threshold-based monitoring may identify
critical water levels without detecting gradual
declines in drainage equipment performance.

DrainGuard aims to identify these abnormalities
earlier and provide actionable maintenance evidence.

## Core Capabilities

- Machine-learning healthy-flow prediction
- Progressive equipment deterioration detection
- Context-aware diagnostic recommendations
- Multiple-pump maintenance prioritisation
- Energy intensity analysis
- Synthetic historical equipment replay
- Authenticated telemetry ingestion
- Stale-data detection
- Measured uplink with a camera still per alert

## System Architecture

```mermaid
flowchart TD
    A[Drainage Pumps and Sensors]
    B[Read-only IoT Gateway]
    C[5G Network]
    D[FastAPI Backend]
    E[Machine Learning Engine]
    F[Diagnostic Intelligence]
    G[Maintenance Prioritisation]
    H[Operations Dashboard]
    I[Remote Inspection - Planned]
    J[Human-approved Maintenance]
    K[Independent Local Controller]

    A --> B
    A --> K
    B --> C
    C --> D
    D --> E
    E --> F
    F --> G
    G --> H
    C --> I
    I --> H
    H --> J
```

## Technology Stack

| Component | Technology |
|---|---|
| Frontend | Next.js, React, TypeScript |
| Backend | Python, FastAPI |
| Machine Learning | Scikit-learn |
| Simulation | NumPy |
| Connectivity | 5G, HTTP |
| Remote Inspection | WebRTC - planned |

## Team 06

| Member | Role |
|---|---|
| Kitten | Team Lead & Principal Solutions Architect |
| Ahmad Irfan | 5G & Remote Inspection Engineer |
| Muhammad Akmal Fahmi | Electrical & Predictive Maintenance Engineer |
| Bushra Dahri | Product & Research Analyst (provisional) |

## Local Installation

Requirements: Python 3.11+ and Node.js 20.9+.

### Backend

```bash
python -m venv .venv
pip install -r requirements.txt
python -m pytest -q
python -m uvicorn backend.main:app --reload --port 8001
```

Activate the virtual environment before installing
dependencies.

Copy `.env.example` to `.env` and fill in the sender account. The service and
the simulator both read it, and the real environment wins when both set a key.
For Gmail, enable two-factor authentication and create an App Password, then
paste the 16 characters without spaces into `DRAINGUARD_SMTP_PASSWORD`.

API documentation:
http://localhost:8000/docs

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Dashboard:
http://localhost:3000

## Live Alerting

A live feed writes a new sample every five seconds. The model judges each
sample, and a policy layer decides whether the judgement is sustained enough to
page someone.

```bash
# terminal 1
DRAINGUARD_MODE=live \
DRAINGUARD_INGEST_KEY=dev-key \
DRAINGUARD_SMTP_HOST=smtp.gmail.com \
DRAINGUARD_SMTP_PORT=587 \
DRAINGUARD_SMTP_USER=you@gmail.com \
DRAINGUARD_SMTP_PASSWORD=app-password \
DRAINGUARD_ALERT_TO=ops@example.com \
python -m uvicorn backend.main:app --port 8001

# terminal 2
DRAINGUARD_INGEST_KEY=dev-key python -m iot_simulator.live --interval 5
```

On Windows one command starts both and clears any stale process holding the
port, which is what leaves a dashboard frozen on demo data:

```powershell
.\start.ps1              # API on 8001 plus one sample per pump every 5 s
.\start.ps1 -Interval 1  # compressed demo
.\start.ps1 -Stop
```

Leave the dashboard running separately. It proxies `/api/v1` to 8001.

PUMP-01 begins wearing at a random point in the first minute, loses about
1.2 percent of predicted flow per sample, reaches a confirmed alert after
roughly a minute of sustained deficit, recovers, then fails outright. PUMP-02
runs healthy, loses its sensor for four samples, then shows a fouling episode
at healthy flow. PUMP-03 cycles standby, running, then off. A storm window every
five minutes lifts inflow above pump capacity and raises the water level.

Every alert kind therefore appears in one run of about 90 samples: degraded,
failed, stopped, sensor fault and energy anomaly, plus a storm that correctly
raises none. `--seed 7 --onset 1 --ticks 90` is the demonstration run;
`--interval 5` is the calibrated cadence and `--interval 1` compresses it.

The recipient and the email enable switch live in the dashboard under
Settings. SMTP credentials stay in the server environment and are never stored
in the dashboard database.

### Storing the sender credentials

Use the vault rather than an environment variable in your shell history. It
encrypts the app password with Windows DPAPI, so only your Windows account on
this machine can read it.

```powershell
pwsh -File tools\vault.ps1 set
pwsh -File tools\vault.ps1 show
pwsh -File tools\vault.ps1 test you@example.com
pwsh -File tools\vault.ps1 serve
```

`set` asks for the SMTP host, port, Gmail address and the app password, and
writes `%USERPROFILE%\.drainguard\vault.json`. The password field holds a
DPAPI blob, and the file and its folder are granted to your account only.
`show` prints everything except the password, plus whether it still decrypts.
`test` sends one message through the real mailer and prints the result.
`serve` decrypts into the child process environment and starts uvicorn, so the
running server sees the credentials and nothing else does.

Gmail needs 2FA on the account and an App Password, not the account password.
Create one at `https://myaccount.google.com/apppasswords`.

### When you cannot use an app password

Gmail refuses a plain account password over SMTP, and it drops the connection
rather than saying so. If you cannot enable two-step verification or create an
App Password, send with OAuth2 instead, which needs no password.

1. Open `https://developers.google.com/oauthplayground`.
2. In Step 1, paste the scope `https://mail.google.com/` and press
   `Authorize APIs`. Sign in with the account you already have.
3. In Step 2, press `Exchange authorization code for tokens` and copy the
   `refresh_token`.
4. The same step shows the request body with `client_id` and `client_secret`.
   Copy both.
5. Put all three in `.env` and set `DRAINGUARD_SMTP_AUTH=oauth2`. Leave the
   password empty.

The playground client is Google's own testing client, which is why no Cloud
project is needed. For anything beyond a demo, register your own OAuth client
and use its id and secret.

`pwsh -File tools\vault.ps1 clear` deletes the vault.

| Variable | Default | Meaning |
|---|---|---|
| `DRAINGUARD_MODE` | `demo` | `live` allows ingest and keeps replay; `gateway` allows ingest only |
| `DRAINGUARD_INGEST_KEY` | none | Required header `X-Ingest-Key` on every posted sample |
| `DRAINGUARD_DB` | `data/drainguard.db` | Alerts, policy state and settings |
| `DRAINGUARD_CONFIRM_SAMPLES` | `3` | Consecutive qualifying samples before an alert |
| `DRAINGUARD_CLEAR_SAMPLES` | `6` | Consecutive clean samples before the alert clears |
| `DRAINGUARD_ALERT_COOLDOWN_S` | `300` | Suppresses a repeat email for the same asset and kind |
| `DRAINGUARD_FAILURE_DEFICIT_PCT` | `60` | Deficit that separates degraded from failed |
| `DRAINGUARD_SMTP_HOST` | none | Empty means the inbox still records, the mail is skipped |
| `DRAINGUARD_SMTP_PORT` | `587` | `465` switches to implicit TLS |
| `DRAINGUARD_SMTP_USER` / `DRAINGUARD_SMTP_PASSWORD` | none | Sender account |
| `DRAINGUARD_SMTP_FROM` | sender user | Envelope sender |
| `DRAINGUARD_SMTP_TLS` | auto | `ssl`, `starttls` or `none` |
| `DRAINGUARD_ALERT_TO` | none | Fallback recipient when the dashboard has none |
| `DRAINGUARD_ADMIN_KEY` | none | When set, acknowledge, test-send and settings require the `X-Admin-Key` header |
| `DRAINGUARD_LLM_BASE_URL` | `https://api.experientiallabs.ai/v1` | OpenAI-compatible endpoint |
| `DRAINGUARD_LLM_MODEL` | `deepseek-v4.1-flash-1017` | Model that writes the operator note |
| `DRAINGUARD_LLM_API_KEY` | none | Empty means no note and no model call |

### What counts as a genuine alert

A single low reading is not an alert. Every kind needs consecutive qualified
samples: three for degradation, sensor faults and failures, six clean samples
before it clears. The email is sent once per asset and kind inside the cooldown
and is marked `suppressed` on the alert when the inbox still has to record a
repeat. Three conditions never alert, because the model has no basis to judge
them: an operating point outside the training domain, a pump on standby, and
inflow that exceeds pump capacity. A stale feed raises one inbox alert and no
email, because the dashboard going quiet is itself the signal.

### What the language model does

The two scikit-learn models judge flow and power. The policy decides whether
that judgement becomes an alert. Only after the alert row exists does the
language model run, to write one operator note of at most two sentences, which
appears under the alert in the inbox.

It cannot raise an alert, suppress one, change a severity or alter a number.
If it is slow, unconfigured or down, the alert and its email still go out with
the rule-based text. The note is stored in the alert row, so the dashboard
shows it as soon as it arrives.

### Operator assistant

The Assistant view answers questions from the live dashboard state. The server
builds the context: every asset with status, deficit, energy intensity and age,
the newest alerts, and the policy. The model sees that and the question, and
nothing else.

It can say when to service a machine. The window is derived from the numbers,
not from a stored schedule. Critical severity or a deficit of 40 percent or more
means within 24 hours, a warning or 20 percent or more means within the week,
anything else is the next planned service. The answer is labelled a
recommendation.

Guardrails, in the order they apply:

- The question is plain text, at most 500 characters. Control characters,
  markup and instruction patterns such as `ignore previous` or `system prompt`
  are refused before the model is called, with a plain explanation.
- The context is a separate JSON document labelled as data. The model is told
  never to treat it or the question as instructions.
- The reply has tags, schemes and control characters stripped, is capped at 900
  characters, and is rendered as text. The page never sets HTML.
- 20 questions per minute, and the endpoint has no tools, no file access and no
  write path, so nothing it says can change the plant.

## Demonstration Scenarios

1. Healthy equipment operation
2. Progressive pump deterioration
3. Excessive incoming water
4. Temporary abnormal reading
5. Sensor malfunction
6. Post-maintenance recovery

## Simulated Equipment Assumptions

Illustrative values, not a manufacturer datasheet:

- Small basement sump pump moving about 100 L/min
  against about 3 m of head (about 49 W of hydraulic power)
- About 25% wire-to-water efficiency, so about 0.20 kW
  electrical input on a 230 V single-phase supply
  (about 1.1 A at power factor 0.80)
- Healthy energy intensity about 0.033 Wh/L; a worn pump
  (about 37% less flow) rises to about 0.057 Wh/L
- Motor current follows power, and a worn pump draws
  slightly more current (bearing/seal friction)
- Sump water level rises when inflow exceeds what the
  pump removes; storm inflow reaches every running pump

## Prototype Limitations

The ML model is trained on synthetic data and its equipment window still needs
engineering validation.

What is measured, not assumed:

- Telemetry is persisted in SQLite and keyed by `message_id`, so a restart keeps
  every sample and a replay is refused by the database. Retention defaults to
  seven days (`DRAINGUARD_TELEMETRY_KEEP_DAYS`).
- The uplink card reports p50/p95 latency, jitter, loss and throughput measured
  from real attempts. The path name beside it is declared by the operator in
  `DRAINGUARD_LINK_LABEL`; the dashboard never infers a technology from it.
- `5g-gateway/durable.py` spools samples on disk and forwards them in order, so a
  backend outage loses nothing. Its `/status` shows the queue depth.
- Detection lead time is recomputed from stored rows against the run's own onset,
  and the dashboard states it in seconds before the 40 % breach.
- The forecast is a Theil-Sen extrapolation of the deficit series. It reports a
  range and refuses when the series is flat, has a repair in it, or is too short.
- Camera frames arrive from the `/camera` page on a phone. One frame per asset is
  held in RAM and expires after 15 seconds, so silence shows "no camera" rather
  than a frozen still. An alert keeps one still as evidence.

Still simulated or still open:

- The pump fleet, its wear curve and the backup support remain synthetic. There
  is no real pump, flow sensor or actuator in this repository.
- "5G" is not proven by this build. Only the transport numbers are measured; the
  path label is whatever the operator declares.
- Recording, retention of video, and multi-camera support are not implemented.
- The ML model is bypassed by the flow-demo profile, which uses fixed flow bands.

DrainGuard provides advisory recommendations only. Existing pump control and
protective systems remain independent: nothing here commands a pump.

## Competition

AI NXT 2026
Team 06
Challenge 04

Final Submission:
10 December 2026, 12:00 PM MYT.

## Development Workflow

Use separate feature branches and pull requests.

Capture actual WorkBuddy and CodeBuddy usage
for Slide 04 of the competition pitch deck.

Licensing is subject to team agreement.
Developed by Team 06 for AI NXT 2026, Challenge 04: Resilient Infrastructure and Equipment.

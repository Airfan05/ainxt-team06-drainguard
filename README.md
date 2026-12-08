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
- 5G remote inspection (planned)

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

## Demonstration Scenarios

1. Healthy equipment operation
2. Progressive pump deterioration
3. Excessive incoming water
4. Temporary abnormal reading
5. Sensor malfunction
6. Post-maintenance recovery

## Prototype Limitations

The initial ML model uses synthetic training data.
The equipment model requires engineering validation.

The initial backend uses in-memory storage.

Live video streaming and verified 5G connectivity
require additional implementation and testing.

DrainGuard provides advisory recommendations only.
Existing pump control and protective systems remain
independent.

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

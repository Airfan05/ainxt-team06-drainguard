# DrainGuard

**AI & 5G-Enabled Predictive Drainage Intelligence** — AI NXT 2026, Team 06, Challenge 04.

A running pump is not necessarily a healthy pump. DrainGuard learns what a healthy pump's flow
and power draw should be at the current water level, compares that with what it measures, and
raises an advisory before a clogged impeller or a blocked discharge pipe turns into a flood.

> Software simulation. Sensor readings, network conditions and inspection frames are synthetic.
> Advisory only: this application never commands a pump. No live 5G link, camera feed or
> validated field measurement is represented.

---

## What is in the repository

| Path | What it does |
|---|---|
| `backend/` | FastAPI service: telemetry ingest, snapshot, alert store, policy, e-mail, model notes |
| `ai_engine/` | The trained baseline models (expected flow, expected power) and residual evaluation |
| `iot_simulator/` | Synthetic pump feed, live pacer, scenario scripts |
| `5g-gateway/` | Sends telemetry to the API the way an edge gateway would |
| `frontend/` | Next.js dashboard, single page, light and dark theme |
| `native/` | Electron shell for Windows, Capacitor project for Android |
| `tests/` | pytest suite for the API, models, alerts and simulator |
| `verify/` | Browser check that drives the running dashboard |

---

## Run it on a new laptop

Prerequisites: **Python 3.11+**, **Node.js 20.9+**, and Git. Windows, macOS and Linux all work.

### 1. Get the code

```bash
git clone https://github.com/MadLuffy15/ainxt-team06-drainguard.git
cd ainxt-team06-drainguard
```

### 2. Backend

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
python -m pytest -q                 # expect all tests to pass
python -m uvicorn backend.main:app --reload --port 8001
```

The API is now at <http://localhost:8001>, with the interactive docs at
<http://localhost:8001/docs>.

### 3. Frontend

In a second terminal:

```bash
cd frontend
npm install
npm run dev
```

The dashboard is at <http://localhost:3000>.

The dashboard calls its own origin and Next.js proxies `/api/v1/*` to the API, so it works on
any port and the backend's CORS list is not a constraint. If the API runs somewhere other than
`http://localhost:8001`, set the origin in `frontend/.env.local`:

```
DRAINGUARD_API_ORIGIN=http://localhost:8001
```

### 4. Check it

- Dashboard loads and shows three pumps with a flow trend.
- `http://localhost:8001/api/v1/health` returns `{"status":"ok", ...}`.
- `frontend` build: `npm run build` exits 0.

---

## API keys and settings

Everything below is optional except the ingest key, which is only needed when you send telemetry
from the simulator or gateway. Copy `.env.example` to `.env` in the repository root and fill in
what you need. `.env` is gitignored; never commit it.

| Variable | Required? | What it is |
|---|---|---|
| `DRAINGUARD_MODE` | no | `demo` seeds synthetic history at start, `live` waits for telemetry. Default `demo`. |
| `DRAINGUARD_INGEST_KEY` | **yes for live ingest** | Shared secret the simulator sends as `X-Ingest-Key`. Any long random string. Without it, `/api/v1/telemetry` refuses writes. |
| `DRAINGUARD_DB` | no | SQLite file path, default `data/drainguard.db`. |
| `DRAINGUARD_LLM_API_KEY` | no | Key for the operator-note model. Without it, alerts keep their rule-based text — the app is fully functional. |
| `DRAINGUARD_LLM_BASE_URL` | no | OpenAI-compatible endpoint. Default `https://api.experientiallabs.ai/v1`. |
| `DRAINGUARD_LLM_MODEL` | no | Default `deepseek-v4.1-flash-1017`. |
| `DRAINGUARD_SMTP_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_FROM` | no | E-mail delivery for alerts. For Gmail, enable 2FA and create an App Password. Leave blank to disable e-mail. |
| `DRAINGUARD_ALERT_TO` | no | Default recipient; the dashboard setting overrides it. |
| `DRAINGUARD_ADMIN_KEY` | no | When set, acknowledge, settings and test-send require this header. |

**The model note is cosmetic, not load-bearing.** `deepseek-v4.1-flash-1017` writes two
sentences of operator guidance *after* the rule engine has already decided the alert. It cannot
raise, suppress or reclassify an alert, and with no key everything still works.

Get the Experiential Labs key from your account dashboard, then paste it into `.env`:

```
DRAINGUARD_LLM_API_KEY=your-key-here
```

---

## Native shells

**Windows** (Electron):

```bash
cd native
npm install
npx electron .
```

Set `DRAINGUARD_APP_URL` to point the shell somewhere other than the local dev server.

**Android** (Capacitor): the app loads the running dashboard, so the phone must be on the same
network as the laptop.

```bash
cd native
npm install
# set the dashboard URL in capacitor.config.ts (default http://192.168.0.5:3001)
npx cap sync android
cd android && ./gradlew assembleDebug
```

The APK lands in `native/android/app/build/outputs/apk/debug/app-debug.apk`. Install with
`adb install app-debug.apk`, or copy it to the phone.

---

## Troubleshooting

- **Dashboard says "Backend unavailable"** — the API is not on the origin in
  `frontend/.env.local`. Start it on 8001 or change that value.
- **No data, empty charts** — the API is in `live` mode with no telemetry yet. Switch
  `DRAINGUARD_MODE=demo` or run the simulator.
- **`npm install` fails on a locked-down machine** — `esbuild` needs its postinstall script
  allowed; approve it and re-run.
- **Port already in use** — the API defaults to 8001 here; 8000 works too if you update the
  frontend origin.

---

## Limitations, stated plainly

Synthetic training data, an in-memory-first SQLite store, and no physical pump, PLC/BMS
integration, camera or live 5G. The model and policy require engineering validation before any
site use. Human operator benefit is not evaluated.

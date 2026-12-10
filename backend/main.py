import asyncio
import os
import random
import secrets

from collections import defaultdict
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
from threading import RLock
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware

from backend.alerts import Monitor, PolicyConfig
from backend.anomaly import assess
from backend.chat import (
    Chat,
    ChatUnavailable,
    Rejected,
    TooMany,
    build_context
)
from backend.env import load_env
from backend.camera import Camera, decode
from backend.flow_profile import FLOW_PROFILE, STATUS_PRIORITY, evaluate_flow
from backend import weather
from backend.flood import forecast as flood_forecast
from backend.flood_agent import explain as explain_flood
from backend.flood import site_config
from backend.forecast import forecast
from backend.leadtime import lead_time
from backend.link import LinkMeter
from backend.llm import Advisor, Llm
from backend.mailer import Mailer
from backend.schemas import (
    AlertSettings,
    ChatRequest,
    LinkSample,
    RunStart,
    Telemetry
)
from backend.store import Store
from ai_engine.model import Baseline, evaluate
from iot_simulator.generate import replay
from iot_simulator.live import FlowFleet


load_env()

MODE = os.getenv("DRAINGUARD_MODE", "demo")

ADMIN_KEY = os.getenv("DRAINGUARD_ADMIN_KEY", "")

STALE_SECONDS = int(
    os.getenv("DRAINGUARD_STALE_SECONDS", "30")
)


def require_admin(x_admin_key: str | None = Header(default=None)):

    if ADMIN_KEY and (
        not x_admin_key
        or not secrets.compare_digest(ADMIN_KEY, x_admin_key)
    ):
        raise HTTPException(
            401, "Admin key required"
        )


@asynccontextmanager
async def lifespan(app):

    task = asyncio.create_task(stale_watchdog())

    try:
        yield
    finally:
        task.cancel()


async def stale_watchdog():

    while True:

        await asyncio.sleep(5)

        try:
            await asyncio.to_thread(stale_tick)
        except Exception:
            continue


def stale_tick():

    with lock:
        monitor.check_stale()


app = FastAPI(
    title="DrainGuard API",
    version="0.1.0",
    description="Predictive Drainage Intelligence",
    lifespan=lifespan
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv(
        "DRAINGUARD_ALLOWED_ORIGINS",
        "http://localhost:3000"
    ).split(","),
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Ingest-Key"]
)

model = Baseline()

store = Store(
    os.getenv("DRAINGUARD_DB", "data/drainguard.db")
)

mailer = Mailer(store)

llm = Llm.from_env()

advisor = Advisor(store, llm)

chat = Chat(llm)

monitor = Monitor(
    store,
    mailer,
    PolicyConfig.from_env(),
    advisor
)

link = LinkMeter()
camera = Camera()
def link_label():
    return os.getenv("DRAINGUARD_LINK_LABEL", "") or None

history = defaultdict(list)
received = {}
lock = RLock()

HISTORY_LIMIT = 500
TELEMETRY_KEEP_DAYS = int(
    os.getenv("DRAINGUARD_TELEMETRY_KEEP_DAYS", "7")
)


def telemetry_row(t, now):

    return {
        "message_id": t.message_id,
        "asset_id": t.asset_id,
        "ts": t.timestamp.isoformat(),
        "source": t.source,
        "simulation_profile": t.simulation_profile,
        "pump_status": t.pump_status,
        "sensor_status": t.sensor_status,
        "water_level_m": t.water_level_m,
        "speed_pct": t.speed_pct,
        "static_head_m": t.static_head_m,
        "discharge_lpm": t.discharge_lpm,
        "inflow_lpm": t.inflow_lpm,
        "power_kw": t.power_kw,
        "current_a": t.current_a,
        "support_for": t.support_for,
        "received_at": now.isoformat()
    }


def remember(t):

    history[t.asset_id].append(t)

    history[t.asset_id].sort(
        key=lambda row: row.timestamp
    )

    if len(history[t.asset_id]) > HISTORY_LIMIT:
        history[t.asset_id].pop(0)

    received[t.asset_id] = datetime.now(timezone.utc)

FRAME_DIR = os.getenv("DRAINGUARD_FRAME_DIR", "data/frames")


def attach_still(alert_id, asset_id):

    frame = camera.fresh_enough(asset_id, max_age_s=10.0)

    if frame is None:
        return None

    os.makedirs(FRAME_DIR, exist_ok=True)

    path = os.path.join(FRAME_DIR, f"{alert_id}.jpg")

    with open(path, "wb") as handle:
        handle.write(frame["jpeg"])

    store.set_alert_snapshot(alert_id, path)

    return path


def add(t):

    if not store.insert_telemetry(
        telemetry_row(t, datetime.now(timezone.utc))
    ):
        return False

    remember(t)

    return True


def hydrate():

    # The database is the source of truth; this only refills the RAM cache
    # so a restart does not blank the snapshot.
    for asset_id in ("PUMP-01", "PUMP-02", "PUMP-03"):

        rows = store.telemetry_series(
            asset_id,
            limit=HISTORY_LIMIT
        )

        for row in rows:
            history[asset_id].append(
                Telemetry.model_construct(
                    message_id=row["message_id"],
                    asset_id=row["asset_id"],
                    timestamp=datetime.fromisoformat(row["ts"]),
                    source=row["source"],
                    simulation_profile=row["simulation_profile"],
                    pump_status=row["pump_status"],
                    sensor_status=row["sensor_status"],
                    water_level_m=row["water_level_m"],
                    speed_pct=row["speed_pct"],
                    static_head_m=row["static_head_m"],
                    discharge_lpm=row["discharge_lpm"],
                    inflow_lpm=row["inflow_lpm"],
                    power_kw=row["power_kw"],
                    current_a=row["current_a"],
                    support_for=row["support_for"]
                )
            )

        if history[asset_id]:
            received[asset_id] = history[asset_id][-1].timestamp


def load_demo(scenario):

    history.clear()
    received.clear()

    now = datetime.now(timezone.utc)

    for t in replay(scenario):
        store.insert_telemetry(telemetry_row(t, now))
        remember(t)


store.prune_telemetry(TELEMETRY_KEEP_DAYS)

if MODE == "demo":
    load_demo("deterioration")
else:
    hydrate()


@app.get("/api/v1/health")
def health():

    return {
        "status": "ok",
        "mode": MODE,
        "model_version": "synthetic-rf-v1",
        "synthetic_holdout_mae_lpm":
            model.synthetic_mae_lpm,
        "synthetic_power_mae_kw":
            model.synthetic_power_mae_kw,
        "advisor_model": (
            llm.model if llm.configured else None
        )
    }


@app.post("/api/v1/demo/replay")
def run_demo(
    scenario: Literal[
        "healthy",
        "deterioration",
        "storm",
        "startup",
        "sensor_fault",
        "repaired"
    ] = "deterioration"
):

    if MODE not in ("demo", "live"):
        raise HTTPException(
            403,
            "Replay disabled outside demo mode"
        )

    with lock:

        physical = any(
            row.source == "physical"
            for rows in history.values()
            for row in rows
        )

        if physical:
            raise HTTPException(
                409,
                "Replay refused while physical telemetry is held"
            )

        load_demo(scenario)

    return {
        "scenario": scenario,
        "source": "synthetic"
    }


FLOW_SCENARIO_SETTING = "flow_scenario"


@app.get("/api/v1/demo/scenario")
def read_flow_scenario():

    return {
        "scenario": store.get_setting(FLOW_SCENARIO_SETTING, "auto")
    }


@app.post("/api/v1/demo/scenario")
def set_flow_scenario(
    scenario: Literal[
        "auto", "healthy", "minor", "major", "critical", "bench"
    ] = "auto"
):

    with lock:

        physical = any(
            row.source == "physical"
            for rows in history.values()
            for row in rows
        )

        if physical:
            raise HTTPException(
                409,
                "Scenario selection refused while physical telemetry is held"
            )

        store.set_settings({FLOW_SCENARIO_SETTING: scenario})

        if scenario == "bench":
            # The bench rig owns PUMP-01 from here; nothing is generated.
            return {"scenario": "bench"}

        if scenario == "auto":
            if MODE == "demo":
                load_demo("deterioration")
            return {"scenario": "auto"}

        raised = []

        if MODE == "demo":

            history.clear()
            received.clear()

            fleet = FlowFleet(5.0, 60.0)
            fleet.pin(scenario)
            rng = random.Random()

            for payload in fleet.sample(rng):

                t = Telemetry(**payload)

                store.insert_telemetry(
                    telemetry_row(t, datetime.now(timezone.utc))
                )
                remember(t)

                result = evaluate(history[t.asset_id], model)

                for alert in monitor.observe(t, result):
                    raised.append(alert["id"])
                    attach_still(alert["id"], alert["asset_id"])

        return {
            "scenario": scenario,
            "alerts": raised
        }


@app.post("/api/v1/telemetry")
def ingest(
    t: Telemetry,
    x_ingest_key: str | None = Header(default=None)
):

    if MODE not in ("gateway", "live"):
        raise HTTPException(
            403,
            "Live ingestion disabled in demo mode"
        )

    key = os.getenv("DRAINGUARD_INGEST_KEY", "")

    if (
        not key
        or not x_ingest_key
        or not secrets.compare_digest(
            key, x_ingest_key
        )
    ):
        raise HTTPException(
            401,
            "Invalid gateway credential"
        )

    if t.timestamp > (
        datetime.now(timezone.utc)
        + timedelta(minutes=2)
    ):
        raise HTTPException(
            422,
            "Future timestamp"
        )

    with lock:

        if (
            history[t.asset_id]
            and (
                history[t.asset_id][-1].source == "physical"
            ) != (
                t.source == "physical"
            )
        ):
            raise HTTPException(
                409,
                "Do not mix physical and simulated data"
            )

        accepted = add(t)

        raised = []

        # Only judge a sample that moved the head of the history. A late
        # packet must not re-confirm an opinion it did not produce.
        if accepted and history[t.asset_id][-1] is t:

            result = evaluate(
                history[t.asset_id],
                model
            )

            # Bench readings are a live number on screen, never an incident.
            if t.source != "bench":
                for alert in monitor.observe(t, result):
                    raised.append(alert["id"])
                    attach_still(alert["id"], alert["asset_id"])

    return {
        "accepted": accepted,
        "duplicate": not accepted,
        "message_id": t.message_id,
        "alerts": raised
    }


@app.get("/api/v1/snapshot")
def snapshot():

    with lock:

        assets = []

        now = datetime.now(timezone.utc)

        for asset, rows in history.items():

            if not rows:
                continue

            result = evaluate(rows, model)

            stale = (
                (MODE in ("gateway", "live") or rows[-1].simulation_profile == FLOW_PROFILE)
                and (
                    now - rows[-1].timestamp
                ).total_seconds() > STALE_SECONDS
            )

            result["stale"] = stale

            if stale:

                result.update(
                    status="unknown",
                    recommendation=(
                        "Telemetry stale. Verify gateway "
                        "and local equipment."
                        + (" Synthetic flow demo only; no real pump control." if rows[-1].simulation_profile == FLOW_PROFILE else "")
                    ),
                    expected_flow_lpm=None,
                    deficit_pct=None,
                    energy_wh_per_l=None
                )

            result["last_received_at"] = (
                received[asset].isoformat()
            )

            result["forecast"] = (
                None if stale else forecast(rows)
            )

            unusual, unusual_reason = (
                (None, None) if stale else assess(asset, rows)
            )

            result["unusual"] = unusual
            result["unusual_reason"] = unusual_reason

            assets.append(result)

        assets.sort(
            key=lambda a: (
                STATUS_PRIORITY.get(a["status"], 10),
                -(a["deficit_pct"] or 0),
                a["asset_id"]
            )
        )

        primary = next((a for a in assets if a["asset_id"] == "PUMP-01"), {})
        backup = next((a for a in assets if a["asset_id"] == "PUMP-03"), {})
        support_active = (
            primary.get("simulation_profile") == FLOW_PROFILE
            and primary.get("source") == "synthetic"
            and primary.get("status") == "critical"
            and not primary.get("stale", True)
            and backup.get("simulation_profile") == FLOW_PROFILE
            and backup.get("source") == "synthetic"
            and backup.get("pump_status") == "running"
            and backup.get("status") in ("healthy", "minor", "major", "critical")
            and backup.get("support_for") == "PUMP-01"
            and not backup.get("stale", True)
        )

        latest_run = next(iter(store.list_runs(limit=1)), None)

        lead = None

        if latest_run:
            lead = lead_time(
                store.telemetry_series(
                    latest_run["asset_id"],
                    since=latest_run["started_at"],
                    limit=5000
                ),
                latest_run
            )

        return {
            "mode": MODE,
            "assets": assets,
            "lead_time": lead,
            "backup_support": {
                "active": bool(support_active),
                "primary_asset_id": "PUMP-01",
                "backup_asset_id": "PUMP-03",
                "simulated": True,
            },
            "storage": "in_memory",
            "link": link.summary(),
            "link_label": link_label(),
            "network_verified": link.summary()["state"] == "up"
        }


@app.get("/api/v1/assets/{asset_id}/telemetry")
def asset_telemetry(
    asset_id: str,
    since: str | None = None,
    limit: int = 500
):

    if asset_id not in ("PUMP-01", "PUMP-02", "PUMP-03"):
        raise HTTPException(404, "Asset not found")

    if limit < 1 or limit > 5000:
        raise HTTPException(
            422,
            "limit must be between 1 and 5000"
        )

    if since is not None:

        try:
            start = datetime.fromisoformat(
                since.replace("Z", "+00:00")
            )
        except ValueError:
            raise HTTPException(
                422,
                "since must be an ISO-8601 timestamp"
            )

        if start.tzinfo is None:
            raise HTTPException(
                422,
                "since must include a timezone"
            )

        since = start.isoformat()

    rows = store.telemetry_series(
        asset_id,
        since=since,
        limit=limit
    )

    return {
        "asset_id": asset_id,
        "count": len(rows),
        "points": [
            {
                "message_id": row["message_id"],
                "timestamp": row["ts"],
                "source": row["source"],
                "pump_status": row["pump_status"],
                "sensor_status": row["sensor_status"],
                "discharge_lpm": row["discharge_lpm"],
                "inflow_lpm": row["inflow_lpm"],
                "water_level_m": row["water_level_m"],
                "speed_pct": row["speed_pct"],
                "static_head_m": row["static_head_m"],
                "power_kw": row["power_kw"],
                "current_a": row["current_a"]
            }
            for row in rows
        ]
    }


@app.get("/api/v1/assets/{asset_id}/history")
def asset_history(asset_id: str):

    with lock:

        if asset_id not in history:
            raise HTTPException(
                404,
                "Asset not found"
            )

        return [
            {
                "timestamp": t.timestamp.isoformat(),
                "expected_flow_lpm": (
                    evaluate_flow(t)["expected_flow_lpm"]
                    if t.simulation_profile == FLOW_PROFILE
                    else model.predict(t)
                ),
                "actual_flow_lpm": t.discharge_lpm,
                "source": t.source
            }
            for t in history[asset_id]
        ]


@app.post("/api/v1/link")
def link_sample(
    sample: LinkSample,
    x_ingest_key: str | None = Header(default=None)
):

    key = os.getenv("DRAINGUARD_INGEST_KEY", "")

    if (
        not key
        or not x_ingest_key
        or not secrets.compare_digest(key, x_ingest_key)
    ):
        raise HTTPException(
            401,
            "Invalid gateway credential"
        )

    with lock:
        link.observe(
            sample.ts,
            sample.attempt_ms,
            sample.ok,
            sample.bytes,
            sample.path_label
        )
        return link.summary()


@app.get("/api/v1/link")
def link_status():

    with lock:
        return {
            "label": link_label(),
            **link.summary()
        }


def require_key(x_ingest_key):

    key = os.getenv("DRAINGUARD_INGEST_KEY", "")

    if (
        not key
        or not x_ingest_key
        or not secrets.compare_digest(key, x_ingest_key)
    ):
        raise HTTPException(
            401,
            "Invalid gateway credential"
        )


@app.post("/api/v1/demo/run")
def start_run(
    run: RunStart,
    x_ingest_key: str | None = Header(default=None)
):

    require_key(x_ingest_key)

    return store.save_run(
        {
            "run_id": run.run_id,
            "asset_id": run.asset_id,
            "profile": run.profile,
            "seed": run.seed,
            "onset_s": run.onset_s,
            "started_at": run.started_at.isoformat(),
            "ended_at": None
        }
    )


@app.post("/api/v1/demo/run/{run_id}/end")
def finish_run(
    run_id: str,
    x_ingest_key: str | None = Header(default=None)
):

    require_key(x_ingest_key)

    run = store.get_run(run_id)

    if run is None:
        raise HTTPException(404, "Run not found")

    return store.end_run(
        run_id,
        datetime.now(timezone.utc).isoformat()
    )


@app.get("/api/v1/metrics/lead-time")
def lead_time_metric(asset_id: str = "PUMP-01", run_id: str | None = None):

    if asset_id not in ("PUMP-01", "PUMP-02", "PUMP-03"):
        raise HTTPException(404, "Asset not found")

    run = store.get_run(run_id) if run_id else None

    # Only the run's own window: an earlier incident on the same asset must
    # not be read as this run's detection.
    rows = store.telemetry_series(
        asset_id,
        since=run["started_at"] if run else None,
        limit=5000
    )

    return {
        "asset_id": asset_id,
        "run": run,
        "lead": lead_time(rows, run),
        "runs": store.list_runs(limit=10)
    }


@app.post("/api/v1/camera/frame")
def camera_frame(payload: dict):

    expected = os.getenv("DRAINGUARD_CAMERA_KEY", "")

    supplied = payload.get("key")

    if (
        not expected
        or not supplied
        or not secrets.compare_digest(str(expected), str(supplied))
    ):
        raise HTTPException(401, "Invalid camera key")

    asset_id = payload.get("asset_id")

    if asset_id not in ("PUMP-01", "PUMP-02", "PUMP-03"):
        raise HTTPException(422, "Unknown asset")

    try:
        captured_at = datetime.fromisoformat(
            str(payload.get("captured_at")).replace("Z", "+00:00")
        )
    except ValueError:
        raise HTTPException(422, "captured_at must be ISO-8601")

    jpeg, error = decode(payload.get("jpeg_b64"))

    if error:
        raise HTTPException(
            413 if "larger" in error else 415,
            error
        )

    camera.put(asset_id, jpeg, captured_at.isoformat())

    return {"accepted": True, "bytes": len(jpeg)}


@app.get("/api/v1/camera/latest")
def camera_latest(asset_id: str = "PUMP-01"):

    frame = camera.latest(asset_id)

    if frame is None:
        raise HTTPException(404, "No fresh frame")

    return Response(
        content=frame["jpeg"],
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Captured-At": frame["captured_at"]
        }
    )


@app.get("/api/v1/camera/link")
def camera_link(asset_id: str = "PUMP-01"):

    return camera.link(asset_id)


@app.get("/api/v1/alerts/{alert_id}/snapshot")
def alert_snapshot(alert_id: str):

    alert = store.get_alert(alert_id)

    if alert is None or not alert.get("snapshot"):
        raise HTTPException(404, "No still for this alert")

    path = alert["snapshot"]

    if not os.path.exists(path):
        raise HTTPException(404, "Still is no longer on disk")

    return FileResponse(path, media_type="image/jpeg")


_flood_cache = {"at": None, "value": None}
FLOOD_CACHE_S = 900


def compute_flood(force=False):

    now = datetime.now(timezone.utc)

    cached = _flood_cache["value"]

    if (
        not force
        and cached is not None
        and _flood_cache["at"] is not None
        and (now - _flood_cache["at"]).total_seconds() < FLOOD_CACHE_S
    ):
        return cached

    config = site_config()

    assets = snapshot()["assets"]

    healthy = sum(
        1 for asset in assets
        if asset.get("status") in ("healthy", "minor", "major")
        and not asset.get("stale", True)
        and asset.get("pump_status") == "running"
    )

    # With no telemetry at all, pump capacity is an assumption, not a measure.
    assumed_pumps = not assets

    if assumed_pumps:
        healthy = int(os.getenv("DRAINGUARD_PUMP_COUNT", "1"))

    rain = None

    if config.get("latitude") is not None and config.get("longitude") is not None:
        try:
            rain = weather.rain_nowcast(config["latitude"], config["longitude"])
        except (OSError, ValueError):
            rain = None

    value = flood_forecast(rain, healthy, config)

    if assumed_pumps and not value["balance"].get("error"):
        value["balance"]["assumptions"].append(
            {"name": "pumps_reporting", "value": healthy, "kind": "assumed"}
        )

    if rain is not None:
        value["river"] = None
        try:
            value["river"] = weather.river_forecast(
                config["latitude"], config["longitude"]
            )
        except (OSError, ValueError):
            value["river"] = None

    if not value["balance"].get("error"):
        model_text = explain_flood(llm, value["balance"], rain)
        if model_text:
            value["narrative"] = model_text
            value["narrative_source"] = "model"
        else:
            value["narrative_source"] = "template"

    _flood_cache["at"] = now
    _flood_cache["value"] = value

    return value


@app.get("/api/v1/flood/forecast")
def flood_status():

    return compute_flood()


@app.post("/api/v1/flood/refresh")
def flood_refresh(x_ingest_key: str | None = Header(default=None)):

    require_key(x_ingest_key)

    return compute_flood(force=True)


@app.get("/api/v1/alerts")
def alert_inbox(limit: int = 50):

    if not 1 <= limit <= 200:
        raise HTTPException(
            422, "limit must be between 1 and 200"
        )

    return {
        "alerts": store.list_alerts(limit),
        "unread": store.unread_count(),
        "policy": asdict(monitor.config)
    }


@app.post("/api/v1/alerts/{alert_id}/ack")
def acknowledge(
    alert_id: str,
    _: None = Depends(require_admin)
):

    row = store.ack_alert(alert_id)

    if row is None:
        raise HTTPException(
            404, "Alert not found"
        )

    return row


@app.get("/api/v1/settings")
def read_settings():

    return settings_payload()


@app.put("/api/v1/settings")
def write_settings(
    payload: AlertSettings,
    _: None = Depends(require_admin)
):

    store.set_settings({
        "alert_email": payload.alert_email.strip(),
        "email_enabled": payload.email_enabled
    })

    return settings_payload()


@app.post("/api/v1/alerts/test")
def test_email(_: None = Depends(require_admin)):

    to = mailer.recipient()

    if not to:
        return {
            "state": "skipped",
            "to": None,
            "error": "no recipient configured"
        }

    state, error = mailer.send_now(
        to,
        "[DrainGuard] Test alert",
        "DrainGuard test message. "
        "Alert delivery is configured.\n"
    )

    return {
        "state": state,
        "to": to,
        "error": error
    }


def settings_payload():

    return {
        "alert_email": store.get_setting(
            "alert_email", ""
        ),
        "email_enabled": store.get_setting(
            "email_enabled", True
        ),
        "smtp_configured": mailer.smtp.configured
    }


@app.post("/api/v1/chat")
def ask_assistant(
    payload: ChatRequest,
    request: Request,
    x_client_id: str | None = Header(default=None)
):

    if not llm.configured:
        raise HTTPException(
            503,
            "The assistant is not configured on this server."
        )

    context = build_context(
        snapshot(),
        store.list_alerts(10),
        asdict(monitor.config)
    )

    try:

        client_key = x_client_id or (
            request.client.host if request.client else None
        )

        reply = chat.ask(
            payload.message,
            context,
            history=payload.history,
            client_key=client_key
        )

    except TooMany as error:

        raise HTTPException(429, str(error))

    except Rejected as error:

        raise HTTPException(400, str(error))

    except ChatUnavailable:

        raise HTTPException(
            503,
            "The assistant is not available right now."
        )

    return {
        "reply": reply,
        "model": llm.model
    }

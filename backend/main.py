import asyncio
import os
import secrets

from collections import defaultdict
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
from threading import RLock
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from backend.alerts import Monitor, PolicyConfig
from backend.chat import (
    Chat,
    ChatUnavailable,
    Rejected,
    TooMany,
    build_context
)
from backend.env import load_env
from backend.llm import Advisor, Llm
from backend.mailer import Mailer
from backend.schemas import AlertSettings, ChatRequest, Telemetry
from backend.store import Store
from ai_engine.model import Baseline, evaluate
from iot_simulator.generate import replay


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

history = defaultdict(list)
received = {}
seen = set()
lock = RLock()


def add(t):

    if t.message_id in seen:
        return False

    seen.add(t.message_id)

    history[t.asset_id].append(t)

    history[t.asset_id].sort(
        key=lambda row: row.timestamp
    )

    if len(history[t.asset_id]) > 500:

        removed = history[t.asset_id].pop(0)

        seen.discard(removed.message_id)

    received[t.asset_id] = datetime.now(timezone.utc)

    return True


def load_demo(scenario):

    history.clear()
    received.clear()
    seen.clear()

    for t in replay(scenario):
        add(t)


if MODE == "demo":
    load_demo("deterioration")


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
            and history[t.asset_id][-1].source
            != t.source
        ):
            raise HTTPException(
                409,
                "Do not mix synthetic and physical data"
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

            raised = [
                alert["id"]
                for alert in monitor.observe(t, result)
            ]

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
                MODE in ("gateway", "live")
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
                    ),
                    expected_flow_lpm=None,
                    deficit_pct=None,
                    energy_wh_per_l=None
                )

            result["last_received_at"] = (
                received[asset].isoformat()
            )

            assets.append(result)

        assets.sort(
            key=lambda a: (
                a["status"] != "maintenance",
                -(a["deficit_pct"] or 0),
                a["asset_id"]
            )
        )

        return {
            "mode": MODE,
            "assets": assets,
            "storage": "in_memory",
            "network_verified": False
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
                "expected_flow_lpm": model.predict(t),
                "actual_flow_lpm": t.discharge_lpm,
                "source": t.source
            }
            for t in history[asset_id]
        ]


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
def ask_assistant(payload: ChatRequest):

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

        reply = chat.ask(payload.message, context)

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

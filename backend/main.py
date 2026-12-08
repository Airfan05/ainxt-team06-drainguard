import os
import secrets

from collections import defaultdict
from datetime import datetime, timezone, timedelta
from threading import RLock
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from backend.schemas import Telemetry
from ai_engine.model import Baseline, evaluate
from iot_simulator.generate import replay


MODE = os.getenv("DRAINGUARD_MODE", "demo")

STALE_SECONDS = int(
    os.getenv("DRAINGUARD_STALE_SECONDS", "30")
)

app = FastAPI(
    title="DrainGuard API",
    version="0.1.0",
    description="Predictive Drainage Intelligence"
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
            model.synthetic_mae_lpm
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

    if MODE != "demo":
        raise HTTPException(
            403,
            "Replay disabled outside demo mode"
        )

    with lock:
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

    if MODE != "gateway":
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

    return {
        "accepted": accepted,
        "duplicate": not accepted,
        "message_id": t.message_id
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
                MODE == "gateway"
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

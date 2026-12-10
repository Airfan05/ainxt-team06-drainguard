"""Bench-source ingestion: stored and shown, never an alert, never an email."""

from collections import defaultdict
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend import main
from backend.alerts import Monitor, PolicyConfig
from backend.schemas import Telemetry
from backend.store import Store


class RecordingQueue:
    def __init__(self):
        self.calls = []

    def enqueue(self, alert):
        self.calls.append(alert)


def bench_payload(**overrides):
    payload = {
        "message_id": "bench-test-1",
        "asset_id": "PUMP-01",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": "bench",
        "simulation_profile": None,
        "pump_status": "running",
        "sensor_status": "ok",
        "discharge_lpm": 25.0,
        "inflow_lpm": None,
        "water_level_m": None,
        "speed_pct": None,
        "static_head_m": None,
        "power_kw": None,
        "current_a": None,
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def api(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "bench.db"))
    mail = RecordingQueue()
    advice = RecordingQueue()
    monitor = Monitor(store, mail, PolicyConfig(cooldown_s=3600), advice)
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "monitor", monitor)
    monkeypatch.setattr(main, "MODE", "live")
    monkeypatch.setattr(main, "STALE_SECONDS", 30)
    monkeypatch.setattr(main, "history", defaultdict(list))
    monkeypatch.setattr(main, "received", {})
    monkeypatch.setenv("DRAINGUARD_INGEST_KEY", "bench-test-only")
    with TestClient(main.app) as client:
        yield client, store, mail, advice
    store.close()


def test_critical_bench_reading_stores_and_never_alerts_or_emails(api):
    client, store, mail, advice = api
    response = client.post(
        "/api/v1/telemetry",
        json=bench_payload(),
        headers={"X-Ingest-Key": "bench-test-only"},
    )
    assert response.status_code == 200
    assert response.json()["accepted"] is True
    assert response.json()["alerts"] == []

    snapshot = client.get("/api/v1/snapshot").json()
    asset = next(a for a in snapshot["assets"] if a["asset_id"] == "PUMP-01")
    assert asset["source"] == "bench"
    assert asset["actual_flow_lpm"] == 25.0
    assert asset["status"] == "critical"
    assert asset["deficit_pct"] == 75.0
    assert "Bench rig reading" in asset["recommendation"]
    assert snapshot["backup_support"]["active"] is False

    assert store.list_alerts() == []
    assert mail.calls == []
    assert advice.calls == []


def test_synthetic_still_rejects_missing_level():
    with pytest.raises(ValidationError):
        Telemetry(**{
            "message_id": "syn-1",
            "asset_id": "PUMP-01",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source": "synthetic",
            "pump_status": "running",
            "sensor_status": "ok",
            "discharge_lpm": 90.0,
            "water_level_m": None,
            "speed_pct": 100.0,
            "static_head_m": 3.0,
        })


@pytest.mark.parametrize("overrides", [
    {"simulation_profile": "flow-demo-v1"},
    {"support_for": "PUMP-01"},
    {"pump_status": "standby"},
])
def test_bench_rejects_profile_support_and_standby(overrides):
    with pytest.raises(ValidationError):
        Telemetry(**bench_payload(**overrides))

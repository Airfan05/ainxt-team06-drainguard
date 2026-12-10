"""Bench and synthetic data may interleave; physical stays isolated."""

from collections import defaultdict
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.store import Store


def sample(source, message_id, **overrides):
    body = {
        "message_id": message_id,
        "asset_id": "PUMP-01",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "pump_status": "running",
        "sensor_status": "ok",
        "water_level_m": 1.2,
        "speed_pct": 80.0,
        "static_head_m": 6.0,
        "discharge_lpm": 72.0,
        "inflow_lpm": 60.0,
        "power_kw": 0.2,
        "current_a": 1.1,
    }
    if source == "bench":
        body.update({
            "water_level_m": None,
            "speed_pct": None,
            "static_head_m": None,
            "power_kw": None,
            "current_a": None,
            "discharge_lpm": 25.0,
        })
    body.update(overrides)
    return body


@pytest.fixture
def api(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "mix.db"))
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "MODE", "live")
    monkeypatch.setattr(main, "history", defaultdict(list))
    monkeypatch.setattr(main, "received", {})
    monkeypatch.setenv("DRAINGUARD_INGEST_KEY", "mix-key")
    yield TestClient(main.app)
    store.close()


def post(api, source, message_id):
    return api.post(
        "/api/v1/telemetry",
        json=sample(source, message_id),
        headers={"X-Ingest-Key": "mix-key"},
    )


def test_bench_after_synthetic_is_accepted(api):
    assert post(api, "synthetic", "s1").status_code == 200
    response = post(api, "bench", "b1")
    assert response.status_code == 200, response.text
    asset = next(
        a for a in api.get("/api/v1/snapshot").json()["assets"]
        if a["asset_id"] == "PUMP-01"
    )
    assert asset["source"] == "bench"
    assert asset["actual_flow_lpm"] == 25.0


def test_synthetic_after_bench_is_accepted(api):
    assert post(api, "bench", "b2").status_code == 200
    assert post(api, "synthetic", "s2").status_code == 200


def test_physical_and_simulated_still_cannot_mix(api):
    assert post(api, "physical", "p3").status_code == 200
    assert post(api, "synthetic", "s3").status_code == 409
    assert post(api, "bench", "b3").status_code == 409

"""Durable telemetry: a restart keeps every sample and rejects a replay."""

import os
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.store import Store


def row(message_id, ts=None, asset_id="PUMP-01"):

    ts = ts or datetime.now(timezone.utc)

    return {
        "message_id": message_id,
        "asset_id": asset_id,
        "ts": ts.isoformat(),
        "source": "synthetic",
        "simulation_profile": None,
        "pump_status": "running",
        "sensor_status": "ok",
        "water_level_m": 1.2,
        "speed_pct": 80.0,
        "static_head_m": 6.0,
        "discharge_lpm": 72.0,
        "inflow_lpm": 60.0,
        "power_kw": 0.2,
        "current_a": 1.1,
        "support_for": None,
        "received_at": ts.isoformat()
    }


@pytest.fixture
def empty_store():

    path = os.path.join(
        tempfile.mkdtemp(prefix="telemetry-"),
        "store.db"
    )

    store = Store(path)
    yield store
    store.close()


def test_insert_accepts_once_then_rejects_duplicate(empty_store):

    assert empty_store.insert_telemetry(row("a")) is True
    assert empty_store.insert_telemetry(row("a")) is False
    assert empty_store.telemetry_count() == 1


def test_series_is_time_ordered_and_filtered(empty_store):

    base = datetime(2026, 1, 1, tzinfo=timezone.utc)

    for index in range(5):
        empty_store.insert_telemetry(
            row(f"s{index}", base + timedelta(seconds=index * 5))
        )

    series = empty_store.telemetry_series("PUMP-01")

    assert [item["message_id"] for item in series] == [
        "s0", "s1", "s2", "s3", "s4"
    ]

    later = empty_store.telemetry_series(
        "PUMP-01",
        since=(base + timedelta(seconds=10)).isoformat()
    )
    assert [item["message_id"] for item in later] == ["s3", "s4"]

    limited = empty_store.telemetry_series("PUMP-01", limit=2)
    assert [item["message_id"] for item in limited] == ["s0", "s1"]

    assert empty_store.telemetry_series("PUMP-02") == []


def test_prune_drops_old_rows_only(empty_store):

    old = datetime.now(timezone.utc) - timedelta(days=30)
    fresh = datetime.now(timezone.utc)

    empty_store.insert_telemetry(row("old", old))
    empty_store.insert_telemetry(row("fresh", fresh))

    assert empty_store.prune_telemetry(7) == 1
    assert empty_store.telemetry_count() == 1
    assert empty_store.telemetry_since("PUMP-01").startswith("2026")


def test_survives_a_reopen_and_still_rejects_the_replay():

    path = os.path.join(
        tempfile.mkdtemp(prefix="telemetry-reopen-"),
        "store.db"
    )

    first = Store(path)
    for index in range(5):
        first.insert_telemetry(row(f"r{index}"))
    first.close()

    second = Store(path)

    assert second.telemetry_count() == 5
    assert second.insert_telemetry(row("r2")) is False
    assert second.telemetry_count() == 5
    second.close()


def test_api_duplicate_is_rejected_after_the_cache_is_cleared(tmp_path, monkeypatch):

    store = Store(str(tmp_path / "api.db"))
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "MODE", "live")
    monkeypatch.setattr(main, "history", defaultdict(list))
    monkeypatch.setattr(main, "received", {})
    monkeypatch.setenv("DRAINGUARD_INGEST_KEY", "telemetry-proof")

    api = TestClient(main.app)

    payload = {
        "message_id": "restart-proof",
        "asset_id": "PUMP-01",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": "synthetic",
        "pump_status": "running",
        "sensor_status": "ok",
        "water_level_m": 1.2,
        "speed_pct": 80.0,
        "static_head_m": 6.0,
        "discharge_lpm": 72.0,
        "inflow_lpm": 60.0,
        "power_kw": 0.2,
        "current_a": 1.1
    }

    headers = {"X-Ingest-Key": "telemetry-proof"}

    first = api.post("/api/v1/telemetry", json=payload, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["accepted"] is True

    # Simulate a restart: RAM cache gone, database intact.
    main.history.clear()
    main.received.clear()

    second = api.post("/api/v1/telemetry", json=payload, headers=headers)
    assert second.status_code == 200, second.text
    assert second.json()["accepted"] is False
    assert store.telemetry_count() == 1
    store.close()

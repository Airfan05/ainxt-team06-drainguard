"""Telemetry query API: the stored series is readable over HTTP."""

import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.store import Store


def payload(message_id, seconds=0, flow=72.0):

    return {
        "message_id": message_id,
        "asset_id": "PUMP-01",
        "timestamp": (
            datetime(2026, 2, 1, tzinfo=timezone.utc)
            + timedelta(seconds=seconds)
        ).isoformat(),
        "source": "synthetic",
        "pump_status": "running",
        "sensor_status": "ok",
        "water_level_m": 1.2,
        "speed_pct": 80.0,
        "static_head_m": 6.0,
        "discharge_lpm": flow,
        "inflow_lpm": 60.0,
        "power_kw": 0.2,
        "current_a": 1.1
    }


@pytest.fixture
def api(tmp_path, monkeypatch):

    store = Store(str(tmp_path / "query.db"))
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "MODE", "live")
    monkeypatch.setattr(main, "history", defaultdict(list))
    monkeypatch.setattr(main, "received", {})
    monkeypatch.setenv("DRAINGUARD_INGEST_KEY", "query-key")

    client = TestClient(main.app)

    yield client

    store.close()


def post(client, message_id, **kwargs):

    response = client.post(
        "/api/v1/telemetry",
        json=payload(message_id, **kwargs),
        headers={"X-Ingest-Key": "query-key"}
    )

    assert response.status_code == 200, response.text


def test_returns_stored_points_newest_last(api):

    for index in range(3):
        post(api, f"p{index}", seconds=index * 5)

    body = api.get("/api/v1/assets/PUMP-01/telemetry").json()

    assert body["asset_id"] == "PUMP-01"
    assert body["count"] == 3
    assert [point["message_id"] for point in body["points"]] == [
        "p0", "p1", "p2"
    ]
    assert body["points"][0]["discharge_lpm"] == 72.0
    assert body["points"][0]["source"] == "synthetic"


def test_since_filters_and_limit_is_bounded(api):

    for index in range(4):
        post(api, f"q{index}", seconds=index * 5)

    since = payload("ignored", seconds=5)["timestamp"]

    body = api.get(
        "/api/v1/assets/PUMP-01/telemetry",
        params={"since": since}
    ).json()
    assert [point["message_id"] for point in body["points"]] == [
        "q2", "q3"
    ]

    limited = api.get(
        "/api/v1/assets/PUMP-01/telemetry",
        params={"limit": 2}
    ).json()
    assert [point["message_id"] for point in limited["points"]] == [
        "q0", "q1"
    ]

    assert api.get(
        "/api/v1/assets/PUMP-01/telemetry", params={"limit": 0}
    ).status_code == 422
    assert api.get(
        "/api/v1/assets/PUMP-01/telemetry", params={"limit": 5001}
    ).status_code == 422


def test_unknown_asset_is_404_and_empty_asset_is_empty_list(api):

    assert api.get(
        "/api/v1/assets/PUMP-99/telemetry"
    ).status_code == 404

    body = api.get("/api/v1/assets/PUMP-02/telemetry").json()
    assert body == {"asset_id": "PUMP-02", "count": 0, "points": []}


def test_since_without_timezone_is_rejected(api):

    assert api.get(
        "/api/v1/assets/PUMP-01/telemetry",
        params={"since": "2026-02-01T00:00:00"}
    ).status_code == 422

    assert api.get(
        "/api/v1/assets/PUMP-01/telemetry",
        params={"since": "not-a-date"}
    ).status_code == 422

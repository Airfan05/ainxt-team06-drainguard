"""Lead time is recomputed from stored rows, so it must match the arithmetic."""

import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.leadtime import lead_time
from backend.store import Store


START = datetime(2026, 4, 1, 12, 0, tzinfo=timezone.utc)


def row(seconds, flow):

    return {
        "message_id": f"t{seconds}",
        "asset_id": "PUMP-01",
        "ts": (START + timedelta(seconds=seconds)).isoformat(),
        "discharge_lpm": flow
    }


RUN = {
    "run_id": "run-1",
    "asset_id": "PUMP-01",
    "profile": "legacy",
    "started_at": START.isoformat(),
    "onset_s": 10
}


def series():

    return [
        row(5, 95.0),
        row(15, 90.0),
        row(25, 85.0),
        row(45, 60.0)
    ]


def test_exact_crossings_give_exact_seconds():

    result = lead_time(series(), RUN)

    assert result["detect_at"].endswith("12:00:25+00:00")
    assert result["breach_at"].endswith("12:00:45+00:00")
    assert result["detect_lead_s"] == 20.0
    assert result["total_lead_s"] == 35.0
    assert result["reached_breach"] is True
    assert result["samples_between"] == 1


def test_no_run_row_still_returns_numbers_and_nulls():

    result = lead_time(series(), None)

    assert result["detect_lead_s"] == 20.0
    assert result["onset_at"] is None
    assert result["total_lead_s"] is None
    assert result["profile"] is None


def test_never_reaching_breach_is_reported_as_false():

    rows = [row(5, 95.0), row(15, 85.0)]

    result = lead_time(rows, RUN)

    assert result["reached_breach"] is False
    assert result["breach_at"] is None
    assert result["detect_lead_s"] is None
    assert result["detect_at"].endswith("12:00:15+00:00")


def test_a_healthy_series_has_no_lead_time_at_all():

    result = lead_time([row(5, 98.0), row(10, 99.0)], RUN)

    assert result["detect_at"] is None
    assert result["detect_lead_s"] is None
    assert result["reached_breach"] is False


@pytest.fixture
def api(tmp_path, monkeypatch):

    store = Store(str(tmp_path / "lead.db"))
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "MODE", "live")
    monkeypatch.setattr(main, "history", defaultdict(list))
    monkeypatch.setattr(main, "received", {})
    monkeypatch.setenv("DRAINGUARD_INGEST_KEY", "lead-key")
    yield TestClient(main.app), store
    store.close()


def test_run_round_trip_and_metric(api):

    client, store = api
    headers = {"X-Ingest-Key": "lead-key"}

    response = client.post(
        "/api/v1/demo/run",
        json={
            "run_id": "run-9",
            "asset_id": "PUMP-01",
            "profile": "legacy",
            "seed": 7,
            "onset_s": 10,
            "started_at": START.isoformat()
        },
        headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["onset_s"] == 10

    assert client.post(
        "/api/v1/demo/run/nope/end", headers=headers
    ).status_code == 404

    for item in series():
        store.insert_telemetry(
            {
                "message_id": item["message_id"],
                "asset_id": "PUMP-01",
                "ts": item["ts"],
                "source": "synthetic",
                "simulation_profile": None,
                "pump_status": "running",
                "sensor_status": "ok",
                "water_level_m": 1.2,
                "speed_pct": 80.0,
                "static_head_m": 6.0,
                "discharge_lpm": item["discharge_lpm"],
                "inflow_lpm": 60.0,
                "power_kw": 0.2,
                "current_a": 1.1,
                "support_for": None,
                "received_at": item["ts"]
            }
        )

    body = client.get(
        "/api/v1/metrics/lead-time",
        params={"asset_id": "PUMP-01", "run_id": "run-9"}
    ).json()

    assert body["run"]["run_id"] == "run-9"
    assert body["lead"]["detect_lead_s"] == 20.0
    assert body["lead"]["total_lead_s"] == 35.0
    assert body["runs"][0]["run_id"] == "run-9"

    ended = client.post("/api/v1/demo/run/run-9/end", headers=headers)
    assert ended.status_code == 200
    assert ended.json()["ended_at"] is not None


def test_metric_is_200_with_no_run_and_unknown_run(api):

    client, _ = api

    body = client.get("/api/v1/metrics/lead-time").json()
    assert body["run"] is None
    assert body["lead"]["detect_at"] is None

    body = client.get(
        "/api/v1/metrics/lead-time", params={"run_id": "missing"}
    ).json()
    assert body["run"] is None

    assert client.get(
        "/api/v1/metrics/lead-time", params={"asset_id": "PUMP-99"}
    ).status_code == 404

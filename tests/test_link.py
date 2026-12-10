"""Measured link health: percentiles, loss, jitter and the up/degraded/down state."""

import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.link import LinkMeter
from backend.store import Store


BASE = datetime(2026, 3, 1, tzinfo=timezone.utc)


def at(seconds):
    return (BASE + timedelta(seconds=seconds)).isoformat()


def test_percentiles_loss_and_jitter_on_a_fixed_list():

    meter = LinkMeter()

    rtts = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]

    for index, rtt in enumerate(rtts):
        meter.observe(at(index * 2), rtt, True, bytes_sent=1000)

    summary = meter.summary()

    assert summary["samples"] == 10
    assert summary["p50_ms"] == 50
    assert summary["p95_ms"] == 100
    assert summary["jitter_ms"] == 10.0
    assert summary["loss_pct"] == 0.0
    # 10 samples * 1000 bytes over 18 s
    assert summary["kbps"] == 4.4
    assert summary["state"] == "up"


def test_loss_over_ten_percent_is_degraded():

    meter = LinkMeter()

    for index in range(10):
        meter.observe(at(index), 20, index < 8)

    summary = meter.summary()

    assert summary["loss_pct"] == 20.0
    assert summary["state"] == "degraded"


def test_slow_p95_is_degraded_and_lost_link_is_down():

    slow = LinkMeter()
    for index in range(5):
        slow.observe(at(index), 700, True)
    assert slow.summary()["state"] == "degraded"

    dead = LinkMeter()
    for index in range(5):
        dead.observe(at(index), None, False)
    summary = dead.summary()
    assert summary["state"] == "down"
    assert summary["p50_ms"] is None
    assert summary["kbps"] in (None, 0.0)


def test_empty_meter_reports_down_with_no_numbers():

    summary = LinkMeter().summary()

    assert summary["state"] == "down"
    assert summary["samples"] == 0
    assert summary["p50_ms"] is None


@pytest.fixture
def api(tmp_path, monkeypatch):

    store = Store(str(tmp_path / "link.db"))
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "MODE", "live")
    monkeypatch.setattr(main, "history", defaultdict(list))
    monkeypatch.setattr(main, "received", {})
    monkeypatch.setattr(main, "link", LinkMeter())
    monkeypatch.setenv("DRAINGUARD_INGEST_KEY", "link-key")
    monkeypatch.setenv("DRAINGUARD_LINK_LABEL", "5G lab CPE")

    yield TestClient(main.app)

    store.close()


def post(client, rtt=20, ok=True, seconds=0, label="5G lab CPE"):

    return client.post(
        "/api/v1/link",
        json={
            "ts": at(seconds),
            "attempt_ms": rtt,
            "ok": ok,
            "bytes": 5000,
            "path_label": label
        },
        headers={"X-Ingest-Key": "link-key"}
    )


def test_ingest_needs_the_key(api):

    response = api.post(
        "/api/v1/link",
        json={"ts": at(0), "attempt_ms": 20, "ok": True, "bytes": 1}
    )

    assert response.status_code == 401


def test_summary_reaches_the_snapshot(api):

    for index in range(5):
        assert post(api, seconds=index).status_code == 200

    status = api.get("/api/v1/link").json()
    assert status["state"] == "up"
    assert status["label"] == "5G lab CPE"

    snapshot = api.get("/api/v1/snapshot").json()
    assert snapshot["network_verified"] is True
    assert snapshot["link_label"] == "5G lab CPE"
    assert snapshot["link"]["samples"] == 5


def test_dropped_attempts_turn_the_snapshot_off(api):

    for index in range(5):
        post(api, seconds=index)

    for index in range(5, 10):
        post(api, rtt=None, ok=False, seconds=index)

    snapshot = api.get("/api/v1/snapshot").json()
    assert snapshot["link"]["state"] in ("degraded", "down")
    assert snapshot["network_verified"] is False

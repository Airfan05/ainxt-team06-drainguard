from collections import defaultdict

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.alerts import Monitor, PolicyConfig
from backend.store import Store
from iot_simulator.live import FlowFleet
import random


class RecordingQueue:

    def __init__(self):
        self.calls = []

    def enqueue(self, alert):
        self.calls.append(alert)


@pytest.fixture
def rig(tmp_path):
    store = Store(str(tmp_path / "pin.db"))
    mail = RecordingQueue()
    advice = RecordingQueue()
    monitor = Monitor(store, mail, PolicyConfig(cooldown_s=3600), advice)
    yield store, mail, advice, monitor
    store.close()


@pytest.fixture
def api(rig, monkeypatch):
    store, mail, advice, monitor = rig
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "monitor", monitor)
    monkeypatch.setattr(main, "MODE", "demo")
    monkeypatch.setattr(main, "STALE_SECONDS", 30)
    monkeypatch.setattr(main, "history", defaultdict(list))
    monkeypatch.setattr(main, "received", {})
    monkeypatch.setenv("DRAINGUARD_INGEST_KEY", "flow-test-only")
    with TestClient(main.app) as client:
        yield client, mail


def pin(client, scenario):
    return client.post(f"/api/v1/demo/scenario?scenario={scenario}")


def test_pin_defaults_to_auto_and_persists(api):
    client, _ = api
    assert client.get("/api/v1/demo/scenario").json()["scenario"] == "auto"
    assert pin(client, "minor").json()["scenario"] == "minor"
    assert client.get("/api/v1/demo/scenario").json()["scenario"] == "minor"
    assert pin(client, "auto").json()["scenario"] == "auto"


def test_pin_rejects_unknown_scenario(api):
    client, _ = api
    assert pin(client, "overflow").status_code == 422


def test_demo_pin_shows_stage_and_fires_one_alert(api):
    client, mail = api
    response = pin(client, "minor").json()
    assert response["scenario"] == "minor"
    assert len(response["alerts"]) == 1
    view = client.get("/api/v1/snapshot").json()
    primary = next(a for a in view["assets"] if a["asset_id"] == "PUMP-01")
    assert primary["status"] == "minor"
    assert 60 <= primary["actual_flow_lpm"] < 80
    assert primary["expected_flow_lpm"] == 100.0
    assert primary["expected_energy_wh_per_l"] == 0.033
    assert view["backup_support"]["active"] is False
    alerts = client.get("/api/v1/alerts").json()["alerts"]
    assert len(alerts) == 1 and alerts[0]["kind"] == "flow_minor"
    assert alerts[0]["severity"] == "minor"
    assert alerts[0]["email"]["state"] == "queued"
    assert alerts[0]["email"]["state"] != "sent"
    assert len(mail.calls) == 1
    duplicate = pin(client, "minor").json()
    assert duplicate["alerts"] == []
    assert len(mail.calls) == 1


def test_demo_critical_pin_starts_simulated_backup(api):
    client, _ = api
    response = pin(client, "critical").json()
    assert len(response["alerts"]) == 1
    view = client.get("/api/v1/snapshot").json()
    primary = next(a for a in view["assets"] if a["asset_id"] == "PUMP-01")
    backup = next(a for a in view["assets"] if a["asset_id"] == "PUMP-03")
    assert primary["status"] == "critical"
    assert "Immediate repair required" in primary["recommendation"]
    assert backup["pump_status"] == "running"
    assert backup["support_for"] == "PUMP-01"
    assert view["backup_support"]["active"] is True
    alert = client.get("/api/v1/alerts").json()["alerts"][0]
    assert alert["kind"] == "flow_critical"
    assert "Synthetic" in alert["message"]


def test_demo_pin_progresses_minor_to_major_on_selection(api):
    client, _ = api
    assert len(pin(client, "minor").json()["alerts"]) == 1
    assert len(pin(client, "major").json()["alerts"]) == 1
    alerts = client.get("/api/v1/alerts").json()["alerts"]
    assert {a["kind"] for a in alerts} == {"flow_minor", "flow_major"}


def test_auto_reset_returns_default_demo(api):
    client, _ = api
    pin(client, "major")
    assert pin(client, "auto").json()["scenario"] == "auto"
    assert client.get("/api/v1/demo/scenario").json()["scenario"] == "auto"


def test_pin_refuses_when_physical_telemetry_held(api):
    client, _ = api
    from backend.schemas import Telemetry
    from datetime import datetime, timezone
    physical = Telemetry(
        message_id="physical-1",
        asset_id="PUMP-01",
        timestamp=datetime.now(timezone.utc),
        source="physical",
        pump_status="running",
        sensor_status="ok",
        water_level_m=1.0,
        speed_pct=100.0,
        static_head_m=3.0,
        discharge_lpm=90.0,
        inflow_lpm=50.0,
        power_kw=0.2,
        current_a=1.0,
    )
    assert main.add(physical)
    assert pin(client, "minor").status_code == 409


def test_fleet_pin_holds_stage_and_unpin_resumes():
    fleet = FlowFleet(5.0, 60.0)
    rng = random.Random(7)
    fleet.pin("minor")
    for _ in range(20):
        primary = fleet.sample(rng)[0]
        assert 60 <= primary["discharge_lpm"] < 80
        assert fleet.pinned == "minor"
    fleet.pin(None)
    assert fleet.pinned is None
    first = fleet.sample(rng)[0]["discharge_lpm"]
    assert 60 <= first < 80
    later = [fleet.sample(rng)[0]["discharge_lpm"] for _ in range(40)]
    assert min(later) < 40


def test_pin_resets_flow_to_stage_band():
    fleet = FlowFleet(5.0, 60.0)
    rng = random.Random(7)
    fleet.pin("critical")
    rows = fleet.sample(rng)
    assert rows[0]["discharge_lpm"] < 40
    assert rows[2]["support_for"] == "PUMP-01"
    fleet.pin("healthy")
    rows = fleet.sample(rng)
    assert 80 <= rows[0]["discharge_lpm"] <= 100
    assert rows[2]["pump_status"] == "standby"
    assert "support_for" not in rows[2]

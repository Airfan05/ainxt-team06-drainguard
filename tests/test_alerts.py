from datetime import datetime, timedelta, timezone

import time

import pytest

from fastapi.testclient import TestClient

from backend import main
from backend.alerts import Monitor, PolicyConfig
from backend.mailer import Mailer, Smtp
from backend.schemas import Telemetry
from backend.store import Store


NOW = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)


class FakeMailer:
    """Records delivery instead of opening a socket."""

    def __init__(self, store):
        self.store = store
        self.sent = []

    def enqueue(self, alert):
        self.sent.append(alert["id"])
        self.store.set_alert_email(
            alert["id"], "sent", "ops@example.com", None
        )
        return "sent"


def telemetry(asset="PUMP-01", **overrides):

    payload = {
        "message_id": "m-1",
        "asset_id": asset,
        "timestamp": NOW,
        "source": "synthetic",
        "pump_status": "running",
        "sensor_status": "ok",
        "water_level_m": 1.0,
        "speed_pct": 100.0,
        "static_head_m": 3.0,
        "discharge_lpm": 100.0,
        "inflow_lpm": 55.0,
        "power_kw": 0.2,
        "current_a": 1.09
    }

    payload.update(overrides)

    return Telemetry(**payload)


def opinion(status="healthy", deficit=None, actual=100.0, expected=100.0):

    return {
        "status": status,
        "deficit_pct": deficit,
        "actual_flow_lpm": actual,
        "expected_flow_lpm": expected
    }


@pytest.fixture
def rig(tmp_path):

    store = Store(str(tmp_path / "alerts.db"))
    mailer = FakeMailer(store)
    monitor = Monitor(store, mailer, PolicyConfig())

    yield store, mailer, monitor

    store.close()


def test_transient_spike_is_filtered(rig):

    store, mailer, monitor = rig

    monitor.observe(telemetry(), opinion("watch", 40.0, 60.0))
    monitor.observe(telemetry(), opinion("healthy"), NOW + timedelta(seconds=5))
    monitor.observe(telemetry(), opinion("healthy"), NOW + timedelta(seconds=10))

    assert store.list_alerts() == []
    assert mailer.sent == []


def test_sustained_degradation_fires_once(rig):

    store, mailer, monitor = rig

    raised = []

    for i in range(4):
        raised += monitor.observe(
            telemetry(),
            opinion("maintenance", 27.0, 73.0),
            NOW + timedelta(seconds=5 * i)
        )

    assert len(raised) == 1
    assert raised[0]["kind"] == "equipment_degraded"
    assert raised[0]["severity"] == "warning"
    assert raised[0]["email"]["state"] == "sent"

    assert len(store.list_alerts()) == 1
    assert store.unread_count() == 1


def test_collapse_is_critical(rig):

    store, mailer, monitor = rig

    monitor.observe(telemetry(), opinion("maintenance", 70.0, 30.0))
    monitor.observe(telemetry(), opinion("maintenance", 70.0, 30.0), NOW + timedelta(seconds=5))
    raised = monitor.observe(telemetry(), opinion("maintenance", 70.0, 30.0), NOW + timedelta(seconds=10))

    assert len(raised) == 1
    assert raised[0]["kind"] == "equipment_failed"
    assert raised[0]["severity"] == "critical"


def test_cooldown_suppresses_the_second_email(rig):

    store, mailer, monitor = rig

    at = NOW

    for _ in range(3):
        monitor.observe(telemetry(), opinion("maintenance", 27.0, 73.0), at)
        at += timedelta(seconds=5)

    for _ in range(6):
        monitor.observe(telemetry(), opinion("healthy"), at)
        at += timedelta(seconds=5)

    fired = []

    for _ in range(3):
        fired += monitor.observe(
            telemetry(), opinion("maintenance", 27.0, 73.0), at
        )
        at += timedelta(seconds=5)

    assert len(fired) == 1
    assert fired[0]["email"]["state"] == "suppressed"

    alerts = store.list_alerts()
    assert len(alerts) == 2
    assert len(mailer.sent) == 1


def test_out_of_domain_never_fires(rig):

    store, mailer, monitor = rig

    unmodellable = {
        "status": "unknown",
        "deficit_pct": None,
        "actual_flow_lpm": None,
        "expected_flow_lpm": None
    }

    for i in range(5):
        monitor.observe(
            telemetry(),
            unmodellable,
            NOW + timedelta(seconds=5 * i)
        )

    assert store.list_alerts() == []


def test_sensor_fault_fires(rig):

    store, mailer, monitor = rig

    raised = []

    for i in range(3):
        raised += monitor.observe(
            telemetry(sensor_status="missing", discharge_lpm=None),
            opinion("unknown"),
            NOW + timedelta(seconds=5 * i)
        )

    assert len(raised) == 1
    assert raised[0]["kind"] == "sensor_fault"


def test_stale_fires_once(rig):

    store, mailer, monitor = rig

    monitor.observe(telemetry(), opinion("healthy"), NOW)

    assert monitor.check_stale(NOW + timedelta(seconds=20)) == []

    first = monitor.check_stale(NOW + timedelta(seconds=60))

    assert len(first) == 1
    assert first[0]["asset_id"] == "PUMP-01"
    assert first[0]["kind"] == "telemetry_stale"

    assert monitor.check_stale(NOW + timedelta(seconds=120)) == []


def test_stale_rearms_after_the_feed_returns(rig):

    store, mailer, monitor = rig

    monitor.observe(telemetry(), opinion("healthy"), NOW)

    assert len(monitor.check_stale(NOW + timedelta(seconds=60))) == 1

    monitor.observe(
        telemetry(),
        opinion("healthy"),
        NOW + timedelta(seconds=61)
    )

    assert len(monitor.check_stale(NOW + timedelta(seconds=120))) == 1


def test_stopped_pump_needs_two_off_samples(rig):

    store, mailer, monitor = rig

    monitor.observe(telemetry(), opinion("healthy"), NOW)

    first = monitor.observe(
        telemetry(pump_status="off", discharge_lpm=0.0),
        opinion("off", None, 0.0),
        NOW + timedelta(seconds=5)
    )

    assert first == []

    raised = monitor.observe(
        telemetry(pump_status="off", discharge_lpm=0.0),
        opinion("off", None, 0.0),
        NOW + timedelta(seconds=10)
    )

    assert len(raised) == 1
    assert raised[0]["kind"] == "equipment_stopped"
    assert raised[0]["severity"] == "critical"


def test_standby_sensor_fault_stays_silent(rig):

    store, mailer, monitor = rig

    for i in range(4):
        monitor.observe(
            telemetry(
                pump_status="standby",
                speed_pct=0.0,
                discharge_lpm=0.0,
                sensor_status="missing"
            ),
            opinion("standby"),
            NOW + timedelta(seconds=5 * i)
        )

    assert store.list_alerts() == []


def test_a_watch_sample_does_not_shorten_a_clear_run(rig):

    store, mailer, monitor = rig

    at = NOW

    for _ in range(3):
        monitor.observe(telemetry(), opinion("maintenance", 27.0, 73.0), at)
        at += timedelta(seconds=5)

    for _ in range(4):
        monitor.observe(telemetry(), opinion("healthy"), at)
        at += timedelta(seconds=5)

    for _ in range(2):
        monitor.observe(telemetry(), opinion("watch", 20.0, 80.0), at)
        at += timedelta(seconds=5)

    for _ in range(3):
        monitor.observe(telemetry(), opinion("maintenance", 27.0, 73.0), at)
        at += timedelta(seconds=5)

    assert len(store.list_alerts()) == 1


@pytest.fixture
def client(tmp_path, monkeypatch):

    store = Store(str(tmp_path / "api.db"))

    mailer = Mailer(
        store,
        Smtp(
            host="",
            port=587,
            user="",
            password="",
            sender="",
            tls="none"
        )
    )

    monitor = Monitor(store, mailer, PolicyConfig())

    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "mailer", mailer)
    monkeypatch.setattr(main, "monitor", monitor)
    monkeypatch.setattr(main, "MODE", "live")
    monkeypatch.setenv("DRAINGUARD_INGEST_KEY", "test-key")
    monkeypatch.setattr(main, "history", __import__("collections").defaultdict(list))
    monkeypatch.setattr(main, "seen", set())
    monkeypatch.setattr(main, "received", {})

    with TestClient(main.app) as test_client:
        yield test_client

    store.close()


def ingest(client, index, discharge, at=None):

    payload = telemetry(
        message_id=f"m-{index}",
        discharge_lpm=discharge,
        timestamp=at or datetime.now(timezone.utc)
    ).model_dump(mode="json")

    response = client.post(
        "/api/v1/telemetry",
        json=payload,
        headers={"X-Ingest-Key": "test-key"}
    )

    assert response.status_code == 200

    return response.json()


def test_ingest_raises_one_alert_and_acks(client):

    for i in range(1, 6):
        ingest(client, i, 60.0)

    inbox = client.get("/api/v1/alerts").json()

    assert len(inbox["alerts"]) == 1
    assert inbox["unread"] == 1
    assert inbox["alerts"][0]["asset_id"] == "PUMP-01"
    assert inbox["policy"]["confirm_samples"] == 3

    alert_id = inbox["alerts"][0]["id"]

    acked = client.post(f"/api/v1/alerts/{alert_id}/ack")

    assert acked.status_code == 200
    assert acked.json()["acked_at"]

    assert client.get("/api/v1/alerts").json()["unread"] == 0
    assert client.post("/api/v1/alerts/nope/ack").status_code == 404


def test_settings_round_trip(client):

    assert client.get("/api/v1/settings").json() == {
        "alert_email": "",
        "email_enabled": True,
        "smtp_configured": False
    }

    saved = client.put(
        "/api/v1/settings",
        json={
            "alert_email": "ops@example.com",
            "email_enabled": False
        }
    )

    assert saved.status_code == 200
    assert saved.json()["alert_email"] == "ops@example.com"
    assert saved.json()["email_enabled"] is False

    assert client.get("/api/v1/settings").json()["alert_email"] == "ops@example.com"

    bad = client.put(
        "/api/v1/settings",
        json={"alert_email": "not-an-address", "email_enabled": True}
    )

    assert bad.status_code == 422


def test_test_email_reports_unconfigured_smtp(client):

    client.put(
        "/api/v1/settings",
        json={"alert_email": "ops@example.com", "email_enabled": True}
    )

    result = client.post("/api/v1/alerts/test").json()

    assert result["state"] == "skipped"
    assert result["error"] == "SMTP not configured"
    assert result["to"] == "ops@example.com"


def test_late_packet_does_not_confirm_an_alert(client):

    base = datetime.now(timezone.utc)

    for index in range(1, 4):
        ingest(client, index, 60.0, base + timedelta(seconds=index))

    for index in range(4, 6):
        ingest(
            client,
            index,
            100.0,
            base - timedelta(seconds=index)
        )

    assert client.get("/api/v1/alerts").json()["alerts"] == []


def test_replay_refuses_while_physical_telemetry_is_held(client):

    payload = telemetry(
        message_id="m-physical",
        source="physical",
        timestamp=datetime.now(timezone.utc)
    ).model_dump(mode="json")

    accepted = client.post(
        "/api/v1/telemetry",
        json=payload,
        headers={"X-Ingest-Key": "test-key"}
    )

    assert accepted.status_code == 200

    replay = client.post(
        "/api/v1/demo/replay",
        params={"scenario": "healthy"}
    )

    assert replay.status_code == 409


def test_admin_key_guards_the_mutating_routes(client, monkeypatch):

    monkeypatch.setattr(main, "ADMIN_KEY", "secret")

    assert client.put(
        "/api/v1/settings",
        json={"alert_email": "ops@example.com", "email_enabled": True}
    ).status_code == 401

    saved = client.put(
        "/api/v1/settings",
        json={"alert_email": "ops@example.com", "email_enabled": True},
        headers={"X-Admin-Key": "secret"}
    )

    assert saved.status_code == 200


def test_settings_reject_a_control_character(client):

    response = client.put(
        "/api/v1/settings",
        json={
            "alert_email": "ops@example.com\nBcc: x@example.com",
            "email_enabled": True
        }
    )

    assert response.status_code == 422


def test_queued_alert_is_retried_after_a_restart(tmp_path):

    store = Store(str(tmp_path / "requeue.db"))

    store.set_settings({
        "alert_email": "ops@example.com",
        "email_enabled": True
    })

    store.insert_alert({
        "id": "al_requeue0001",
        "asset_id": "PUMP-01",
        "kind": "equipment_degraded",
        "severity": "warning",
        "status": "maintenance",
        "deficit_pct": 27.0,
        "expected_flow_lpm": 100.0,
        "actual_flow_lpm": 73.0,
        "message": "queued before a restart",
        "source": "synthetic",
        "raised_at": NOW.isoformat(),
        "email_state": "queued",
        "email_to": "ops@example.com"
    })

    sent = []

    class Recording(Mailer):
        def _deliver(self, to, subject, body):
            sent.append((to, subject))

    Recording(
        store,
        Smtp(
            host="smtp.test",
            port=25,
            user="alerts@test",
            password="secret",
            sender="alerts@test",
            tls="none"
        )
    )

    deadline = time.time() + 10

    while time.time() < deadline and not sent:
        time.sleep(0.02)

    deadline = time.time() + 10

    while time.time() < deadline:
        if store.get_alert("al_requeue0001")["email"]["state"] == "sent":
            break
        time.sleep(0.02)

    assert sent == [
        ("ops@example.com", "[DrainGuard WARNING] PUMP-01 equipment degraded")
    ]

    assert store.get_alert("al_requeue0001")["email"]["state"] == "sent"

    store.close()

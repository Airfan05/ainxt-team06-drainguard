from datetime import datetime, timedelta, timezone

import pytest

from ai_engine.model import Baseline, evaluate
from backend.alerts import Monitor, PolicyConfig
from backend.schemas import Telemetry
from backend.store import Store
from iot_simulator.generate import healthy_flow, healthy_power


NOW = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)

LEVEL = 1.0
SPEED = 100.0
HEAD = 3.0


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


def row(baseline, excess_pct=0.0, **overrides):

    payload = {
        "message_id": "m-1",
        "asset_id": "PUMP-01",
        "timestamp": NOW,
        "source": "synthetic",
        "pump_status": "running",
        "sensor_status": "ok",
        "water_level_m": LEVEL,
        "speed_pct": SPEED,
        "static_head_m": HEAD,
        "discharge_lpm": healthy_flow(LEVEL, SPEED, HEAD),
        "inflow_lpm": 55.0,
        "power_kw": 0.0,
        "current_a": 3.0
    }

    payload.update(overrides)

    probe = Telemetry(**payload)

    payload["power_kw"] = round(
        baseline.predict_power(probe) * (1 + excess_pct / 100),
        4
    )

    return Telemetry(**payload)


@pytest.fixture(scope="module")
def baseline():

    return Baseline()


@pytest.fixture
def rig(tmp_path):

    store = Store(str(tmp_path / "energy.db"))
    mailer = FakeMailer(store)
    monitor = Monitor(store, mailer, PolicyConfig())

    yield store, mailer, monitor

    store.close()


def test_power_prediction_matches_the_healthy_curve(baseline):

    expected = healthy_power(
        healthy_flow(LEVEL, SPEED, HEAD),
        HEAD
    )

    assert abs(
        baseline.predict_power(row(baseline)) - expected
    ) < 0.05


def test_evaluate_reports_power_excess(baseline):

    healthy = evaluate([row(baseline)], baseline)

    assert abs(healthy["power_excess_pct"]) < 1

    wasteful = evaluate([row(baseline, 50.0)], baseline)

    assert wasteful["power_excess_pct"] > 40


def test_power_excess_uses_a_fixed_baseline(baseline):

    expected = healthy_power(healthy_flow(LEVEL, SPEED, HEAD), HEAD)

    assert 0.18 < expected < 0.22
    assert abs(baseline.predict_power(row(baseline)) - expected) < 0.05

    sample = row(baseline)
    data = sample.model_dump(mode="json")
    data["power_kw"] = round(sample.power_kw * 1.45, 4)

    result = evaluate([Telemetry(**data)], baseline)

    assert 35 < result["power_excess_pct"] < 45


def test_over_delivery_is_not_an_energy_fault(baseline):

    data = row(baseline).model_dump(mode="json")
    data["discharge_lpm"] = 140.0
    data["power_kw"] = round(healthy_power(140.0, HEAD), 4)

    result = evaluate([Telemetry(**data)], baseline)

    assert result["status"] == "healthy"
    assert result["power_excess_pct"] is None


def test_sustained_power_excess_fires_once(baseline, rig):

    store, mailer, monitor = rig

    raised = []

    for i in range(3):

        t = row(baseline, 30.0)

        raised += monitor.observe(
            t,
            evaluate([t], baseline),
            NOW + timedelta(seconds=5 * i)
        )

    assert len(raised) == 1
    assert raised[0]["kind"] == "energy_anomaly"
    assert raised[0]["severity"] == "warning"

    assert "30% excess at healthy flow" in raised[0]["message"]

    assert len(store.list_alerts()) == 1
    assert len(mailer.sent) == 1


@pytest.mark.parametrize("excess", [20.0, 5.0])
def test_small_excess_never_fires(baseline, rig, excess):

    store, mailer, monitor = rig

    for i in range(4):

        t = row(baseline, excess)

        monitor.observe(
            t,
            evaluate([t], baseline),
            NOW + timedelta(seconds=5 * i)
        )

    assert store.list_alerts() == []


def test_degraded_pump_does_not_raise_energy_anomaly(baseline, rig):

    store, mailer, monitor = rig

    history = []

    for i in range(5):

        t = row(
            baseline,
            30.0,
            discharge_lpm=healthy_flow(LEVEL, SPEED, HEAD) * 0.6
        )

        history.append(t)

        monitor.observe(
            t,
            evaluate(history, baseline),
            NOW + timedelta(seconds=5 * i)
        )

    kinds = {
        alert["kind"]
        for alert in store.list_alerts()
    }

    assert "equipment_degraded" in kinds
    assert "energy_anomaly" not in kinds

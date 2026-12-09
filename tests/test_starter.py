from fastapi.testclient import TestClient

from backend.main import app, model
from iot_simulator.generate import replay


client = TestClient(app)


def test_synthetic_holdout():

    assert model.synthetic_mae_lpm < 4


def result(scenario):

    response = client.post(

        "/api/v1/demo/replay",

        params={
            "scenario": scenario
        }

    )

    assert response.status_code == 200

    assets = client.get(
        "/api/v1/snapshot"
    ).json()["assets"]

    return next(
        asset for asset in assets
        if asset["asset_id"] == "PUMP-01"
    )


def test_scenarios():

    assert (
        result("healthy")["status"]
        == "healthy"
    )

    degraded = result("deterioration")

    assert (
        degraded["status"]
        == "maintenance"
    )

    assert degraded["deficit_pct"] > 25

    assert (
        result("storm")["status"]
        == "capacity_exceeded"
    )

    assert (
        result("startup")["status"]
        == "watch"
    )

    assert (
        result("sensor_fault")["status"]
        == "unknown"
    )

    assert (
        result("repaired")["status"]
        == "healthy"
    )


def test_history_and_ingestion_disabled():

    result("deterioration")

    history = client.get(
        "/api/v1/assets/PUMP-01/history"
    ).json()

    assert len(history) == 14

    telemetry = next(
        replay()
    ).model_dump(mode="json")

    response = client.post(
        "/api/v1/telemetry",
        json=telemetry
    )

    assert response.status_code == 403



def test_storm_reaches_every_running_pump():
    client.post("/api/v1/demo/replay", params={"scenario": "storm"})
    assets = client.get("/api/v1/snapshot").json()["assets"]
    status = {a["asset_id"]: a["status"] for a in assets}

    assert status["PUMP-01"] == "capacity_exceeded"
    assert status["PUMP-02"] == "capacity_exceeded"
    assert status["PUMP-03"] == "standby"


def test_realistic_electrical_values():
    # ~0.2 kW for ~100 L/min at 3 m on 230 V single-phase
    running = [t for t in replay("healthy") if t.pump_status == "running"]

    for t in running:
        wh_per_litre = t.power_kw * 1000 / (60 * t.discharge_lpm)

        assert 0.15 < t.power_kw < 0.25
        assert 0.8 < t.current_a < 1.4
        assert 0.02 < wh_per_litre < 0.05


def test_worn_pump_draws_more_current():
    pump = [t for t in replay("deterioration") if t.asset_id == "PUMP-01"]

    assert pump[-1].current_a > pump[0].current_a * 1.05


def test_water_level_rises_when_pump_cannot_keep_up():
    pump = [t for t in replay("storm") if t.asset_id == "PUMP-01"]

    assert pump[-1].water_level_m > pump[0].water_level_m + 0.1

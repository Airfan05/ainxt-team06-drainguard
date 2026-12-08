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

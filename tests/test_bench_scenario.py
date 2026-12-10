"""Bench (live) scenario: the rig owns PUMP-01 and the simulator stays off it."""

import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.store import Store
from iot_simulator import live


@pytest.fixture
def api(tmp_path, monkeypatch):

    store = Store(str(tmp_path / "bench-scenario.db"))
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "MODE", "live")
    yield TestClient(main.app)
    store.close()


def test_bench_is_an_accepted_scenario(api):

    response = api.post("/api/v1/demo/scenario", params={"scenario": "bench"})

    assert response.status_code == 200, response.text
    assert response.json() == {"scenario": "bench"}
    assert api.get("/api/v1/demo/scenario").json() == {"scenario": "bench"}


def test_an_unknown_scenario_is_refused(api):

    assert api.post(
        "/api/v1/demo/scenario", params={"scenario": "flood"}
    ).status_code == 422


def test_the_simulator_leaves_pump_01_to_the_rig(monkeypatch):

    posted = []

    monkeypatch.setattr(live, "fetch_scenario", lambda url: "bench")
    monkeypatch.setattr(
        live, "post",
        lambda url, payload, key: posted.append(payload)
    )
    monkeypatch.setattr(live, "post_link", lambda *args, **kwargs: None)

    live.run(
        url="http://127.0.0.1:9",
        interval=0.01,
        key="k",
        ticks=1,
        profile="flow-demo",
        sleep=lambda seconds: None
    )

    assets = {payload["asset_id"] for payload in posted}

    assert posted, "nothing was posted at all"
    assert "PUMP-01" not in assets
    assert {"PUMP-02", "PUMP-03"} <= assets


def test_auto_still_feeds_every_pump(monkeypatch):

    posted = []

    monkeypatch.setattr(live, "fetch_scenario", lambda url: "auto")
    monkeypatch.setattr(
        live, "post",
        lambda url, payload, key: posted.append(payload)
    )
    monkeypatch.setattr(live, "post_link", lambda *args, **kwargs: None)

    live.run(
        url="http://127.0.0.1:9",
        interval=0.01,
        key="k",
        ticks=1,
        profile="flow-demo",
        sleep=lambda seconds: None
    )

    assert {payload["asset_id"] for payload in posted} == {
        "PUMP-01", "PUMP-02", "PUMP-03"
    }

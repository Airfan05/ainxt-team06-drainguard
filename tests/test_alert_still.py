"""Alert stills: an alert carries what the pump looked like when it fired."""

import base64
import io
import os

from collections import defaultdict
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from PIL import Image

from backend import main
from backend.alerts import Monitor, PolicyConfig
from backend.camera import Camera
from backend.store import Store



def jpeg_bytes(size=(32, 32)):
    """A real JPEG: magic bytes alone are no longer accepted."""

    buffer = io.BytesIO()
    Image.new("RGB", size, (12, 34, 56)).save(buffer, "JPEG")
    return buffer.getvalue()



def frame(asset_id="PUMP-01"):

    return {
        "key": "camera-key",
        "asset_id": asset_id,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "jpeg_b64": base64.b64encode(jpeg_bytes()).decode()
    }


def sample(message_id="still-1", flow=25.0):

    return {
        "message_id": message_id,
        "asset_id": "PUMP-01",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": "synthetic",
        "simulation_profile": "flow-demo-v1",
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

    store = Store(str(tmp_path / "still.db"))
    class Sink:
        def __init__(self):
            self.calls = []

        def enqueue(self, alert):
            self.calls.append(alert)

        def note(self, alert):
            self.calls.append(alert)

    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(
        main,
        "monitor",
        Monitor(store, Sink(), PolicyConfig(cooldown_s=300), Sink())
    )
    monkeypatch.setattr(main, "MODE", "live")
    monkeypatch.setattr(main, "camera", Camera())
    monkeypatch.setattr(main, "history", defaultdict(list))
    monkeypatch.setattr(main, "received", {})
    monkeypatch.setattr(main, "FRAME_DIR", str(tmp_path / "frames"))
    monkeypatch.setenv("DRAINGUARD_INGEST_KEY", "ingest")
    monkeypatch.setenv("DRAINGUARD_CAMERA_KEY", "camera-key")
    yield TestClient(main.app), store
    store.close()


def test_a_critical_alert_saves_a_still(api):

    client, store = api

    assert client.post("/api/v1/camera/frame", json=frame()).status_code == 200

    # Three consecutive bad samples is the raise threshold.
    for index in range(4):
        client.post(
            "/api/v1/telemetry",
            json=sample(f"still-{index}"),
            headers={"X-Ingest-Key": "ingest"}
        )

    alerts = store.list_alerts()
    assert alerts
    with_still = [alert for alert in alerts if alert["snapshot"]]

    assert with_still
    path = with_still[0]["snapshot"]
    assert os.path.exists(path)
    assert open(path, "rb").read() == jpeg_bytes()

    response = client.get(f"/api/v1/alerts/{with_still[0]['id']}/snapshot")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"


def test_an_alert_without_a_camera_has_no_still(api):

    client, store = api

    for index in range(4):
        client.post(
            "/api/v1/telemetry",
            json=sample(f"camless-{index}"),
            headers={"X-Ingest-Key": "ingest"}
        )

    alerts = store.list_alerts()
    assert alerts
    assert all(alert["snapshot"] is None for alert in alerts)

    assert client.get(
        f"/api/v1/alerts/{alerts[0]['id']}/snapshot"
    ).status_code == 404


def test_an_unknown_alert_is_404(api):

    client, _ = api

    assert client.get("/api/v1/alerts/nope/snapshot").status_code == 404

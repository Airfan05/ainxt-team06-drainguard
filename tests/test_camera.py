"""Camera frame path: caps before decode, one fresh frame, stale is not live."""

import base64
import io
import threading

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from PIL import Image

from backend import main
from backend.camera import Camera, decode
from backend.store import Store



def jpeg_bytes(size=(32, 32)):
    """A real JPEG: magic bytes alone are no longer accepted."""

    buffer = io.BytesIO()
    Image.new("RGB", size, (12, 34, 56)).save(buffer, "JPEG")
    return buffer.getvalue()



def frame(asset_id="PUMP-01", captured_at=None, blob=None):

    blob = jpeg_bytes() if blob is None else blob

    return {
        "key": "camera-key",
        "asset_id": asset_id,
        "captured_at": (
            captured_at
            or datetime.now(timezone.utc).isoformat()
        ),
        "jpeg_b64": base64.b64encode(blob).decode()
    }


@pytest.fixture
def api(tmp_path, monkeypatch):

    store = Store(str(tmp_path / "camera.db"))
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "camera", Camera())
    monkeypatch.setenv("DRAINGUARD_CAMERA_KEY", "camera-key")
    yield TestClient(main.app)
    store.close()


def test_missing_or_wrong_key_is_401(api):

    assert api.post(
        "/api/v1/camera/frame", json={**frame(), "key": ""}
    ).status_code == 401
    assert api.post(
        "/api/v1/camera/frame", json={**frame(), "key": "nope"}
    ).status_code == 401


def test_non_jpeg_is_415_and_oversize_is_413(api):

    assert api.post(
        "/api/v1/camera/frame",
        json=frame(blob=b"not a jpeg at all")
    ).status_code == 415

    huge = b"\xff\xd8\xff" + b"0" * (401 * 1024)
    assert api.post(
        "/api/v1/camera/frame", json=frame(blob=huge)
    ).status_code == 413

    # Magic bytes but no decodable image: the browser could never draw it.
    assert api.post(
        "/api/v1/camera/frame",
        json=frame(blob=b"\xff\xd8\xff\xe0" + b"0" * 40 + b"\xff\xd9")
    ).status_code == 415


def test_latest_is_404_before_any_frame(api):

    assert api.get("/api/v1/camera/latest").status_code == 404


def test_a_valid_frame_round_trips_with_no_store(api):

    assert api.post(
        "/api/v1/camera/frame", json=frame()
    ).status_code == 200

    response = api.get("/api/v1/camera/latest")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-captured-at"]
    assert response.content == jpeg_bytes()


def test_a_stale_frame_is_not_served_as_live(api, monkeypatch):

    module = main.camera
    api.post("/api/v1/camera/frame", json=frame())

    # Age the frame past the freshness window.
    module.frames["PUMP-01"]["received_mono"] -= 60

    assert api.get("/api/v1/camera/latest").status_code == 404


def test_link_reports_fps_and_throughput(api):

    for _ in range(4):
        api.post("/api/v1/camera/frame", json=frame())

    body = api.get("/api/v1/camera/link").json()

    assert body["fps"] > 0
    assert body["kbps"] > 0


def test_decode_rejects_oversize_before_base64(monkeypatch):

    import backend.camera as module

    monkeypatch.setattr(module, "MAX_BYTES", 16)

    jpeg, error = decode(base64.b64encode(b"\xff\xd8\xff" + b"0" * 100).decode())

    assert jpeg is None
    assert "400 KB" in error

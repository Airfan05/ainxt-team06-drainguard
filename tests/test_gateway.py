"""Durable gateway: the spool survives an outage, order is kept, nothing duplicates."""

import importlib.util
import json
import threading
import urllib.error
import urllib.request

from datetime import datetime, timezone
from pathlib import Path

import pytest

from pydantic import ValidationError


MODULE_PATH = Path(__file__).resolve().parents[1] / "5g-gateway" / "durable.py"
spec = importlib.util.spec_from_file_location("durable_gateway", MODULE_PATH)
durable = importlib.util.module_from_spec(spec)
spec.loader.exec_module(durable)

Gateway = durable.Gateway
Spool = durable.Spool
make_server = durable.make_server


def sample(message_id, seconds=0):

    return {
        "schema_version": "1.0",
        "message_id": message_id,
        "asset_id": "PUMP-01",
        "timestamp": datetime.fromtimestamp(
            1770000000 + seconds, tz=timezone.utc
        ).isoformat(),
        "source": "synthetic",
        "pump_status": "running",
        "sensor_status": "ok",
        "water_level_m": 1.2,
        "speed_pct": 80.0,
        "static_head_m": 6.0,
        "discharge_lpm": 72.0,
        "inflow_lpm": 60.0,
        "power_kw": 0.2,
        "current_a": 1.1
    }


@pytest.fixture
def spool(tmp_path):

    return Spool(tmp_path / "spool", max_mb=1)


def test_spool_writes_atomically_and_counts(spool):

    spool.write("a", sample("a"))
    spool.write("b", sample("b"))

    assert [path.name.split("_", 1)[1] for path in spool.files()] == [
        "a.json", "b.json"
    ]
    assert spool.full() is False


def test_upstream_failing_then_succeeding_delivers_once_in_order(spool):

    spool.write("a", sample("a", 0))
    spool.write("b", sample("b", 5))
    spool.write("c", sample("c", 10))

    attempts = []
    delivered = []

    def send(body):
        attempts.append(body["message_id"])
        if len(attempts) <= 2:
            raise OSError("connection refused")
        delivered.append(body["message_id"])
        return 200

    gateway = Gateway(spool, send=send)

    # Two failed passes deliver nothing and keep every file.
    assert gateway.flush_once() == 0
    assert gateway.flush_once() == 0
    assert len(spool.files()) == 3
    assert gateway.failed == 2
    assert gateway.last_error and "OSError" in gateway.last_error

    # The link is back: the whole backlog goes in one ordered pass.
    assert gateway.flush_once() == 3
    assert delivered == ["a", "b", "c"]
    assert spool.files() == []
    assert gateway.sent == 3
    assert gateway.last_error is None
    assert attempts[:3] == ["a", "a", "a"]


def test_a_duplicate_acknowledgement_deletes_the_file(spool):

    spool.write("dup", sample("dup"))

    gateway = Gateway(spool, send=lambda body: 200)
    gateway.flush_once()

    assert spool.files() == []


def test_five_hundred_three_is_a_failure_not_a_delete(spool):

    spool.write("busy", sample("busy"))

    gateway = Gateway(spool, send=lambda body: 503)
    gateway.flush_once()

    assert len(spool.files()) == 1
    assert gateway.failed == 1
    assert "503" in gateway.last_error


def test_handler_rejects_junk_and_reports_status(spool):

    gateway = Gateway(spool, send=lambda body: 200)
    server = make_server(gateway, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    base = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(
                urllib.request.Request(
                    f"{base}/api/v1/telemetry",
                    data=b'{"message_id": "x"}',
                    headers={"Content-Type": "application/json"},
                    method="POST"
                ),
                timeout=5
            )
        assert error.value.code == 422

        request = urllib.request.Request(
            f"{base}/api/v1/telemetry",
            data=json.dumps(sample("ok-1")).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            assert response.status == 200

        status = json.load(
            urllib.request.urlopen(f"{base}/status", timeout=5)
        )
        assert status["queued"] == 1
        assert status["upstream"].startswith("http")

    finally:
        server.shutdown()
        server.server_close()


def test_a_full_spool_refuses_with_503(spool):

    spool.max_bytes = 1
    spool.write("a", sample("a"))

    gateway = Gateway(spool, send=lambda body: 200)
    server = make_server(gateway, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    base = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(
                urllib.request.Request(
                    f"{base}/api/v1/telemetry",
                    data=json.dumps(sample("b")).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST"
                ),
                timeout=5
            )
        assert error.value.code == 503
        assert len(spool.files()) == 1
    finally:
        server.shutdown()
        server.server_close()

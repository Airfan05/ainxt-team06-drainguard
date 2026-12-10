"""Tests for the bench-rig serial/replay bridge in firmware/bridge.py."""

import importlib.util
import json
from pathlib import Path

import pytest

from backend.flow_profile import classify_flow
from backend.schemas import Telemetry


BRIDGE_PATH = Path(__file__).resolve().parents[1] / "firmware" / "bridge.py"

spec = importlib.util.spec_from_file_location("bench_bridge", BRIDGE_PATH)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


BAND_FIXTURE = [
    (92.0, "healthy"),
    (72.4, "minor"),
    (50.0, "major"),
    (25.0, "critical"),
]


def bench_line(flow, band, t_ms=12345, confirmed=0, pump03=0):
    return json.dumps({
        "t_ms": t_ms,
        "flow_lpm": flow,
        "band": band,
        "deficit_pct": round(100.0 - flow, 1),
        "pump01_pct": int(flow),
        "pump03": pump03,
        "confirmed": confirmed,
    })


def test_band_parity_with_product_flow_profile():
    for flow, band in BAND_FIXTURE:
        payload = bridge.to_telemetry(bench_line(flow, band))
        assert payload is not None
        assert payload["discharge_lpm"] == flow
        # Parity proof: the firmware's band string must match the product's
        # classify_flow for the same flow, asserted against literal values.
        assert classify_flow(flow) == band


def test_payload_fields_literal():
    payload = bridge.to_telemetry(bench_line(72.4, "minor", t_ms=12345))
    assert payload["message_id"] == "bench-12345"
    assert payload["asset_id"] == "PUMP-01"
    assert payload["source"] == "bench"
    assert payload["simulation_profile"] is None
    assert payload["pump_status"] == "running"
    assert payload["sensor_status"] == "ok"
    assert payload["discharge_lpm"] == 72.4
    assert payload["inflow_lpm"] is None
    assert payload["water_level_m"] is None
    assert payload["speed_pct"] is None
    assert payload["static_head_m"] is None
    assert payload["power_kw"] is None
    assert payload["current_a"] is None
    assert isinstance(payload["timestamp"], str)
    assert payload["timestamp"].endswith("+00:00")


@pytest.mark.parametrize("bad", [
    "not json",
    "[1, 2, 3]",
    json.dumps({"t_ms": 1}),
    json.dumps({"flow_lpm": 72.4}),
    json.dumps({"t_ms": "abc", "flow_lpm": 72.4}),
    json.dumps({"t_ms": 1, "flow_lpm": "high"}),
])
def test_malformed_lines_return_none(bad):
    assert bridge.to_telemetry(bad) is None


def test_run_skips_bad_line_and_posts_valid(capsys):
    posted = []
    lines = ["garbage line", bench_line(72.4, "minor")]
    result = bridge.run(lines, posted.append)
    assert result == 0
    assert len(posted) == 1
    assert posted[0]["discharge_lpm"] == 72.4
    assert "malformed" in capsys.readouterr().err


def test_run_post_failure_exits_1(capsys):
    def fail(payload):
        raise OSError("connection refused")
    result = bridge.run([bench_line(72.4, "minor")], fail)
    assert result == 1
    assert "post failed" in capsys.readouterr().err


def test_confirmed_and_pump03_never_alter_mapping():
    for flow, band in BAND_FIXTURE:
        payload = bridge.to_telemetry(
            bench_line(flow, band, confirmed=1, pump03=1)
        )
        assert payload["source"] == "bench"
        assert "support_for" not in payload
        assert "confirmed" not in payload
        assert "pump03" not in payload


def test_bridge_payload_is_accepted_by_the_telemetry_schema():
    for flow, band in BAND_FIXTURE:
        payload = bridge.to_telemetry(bench_line(flow, band))
        parsed = Telemetry(**payload)
        assert parsed.source == "bench"
        assert parsed.discharge_lpm == flow
        assert parsed.simulation_profile is None
        assert parsed.support_for is None

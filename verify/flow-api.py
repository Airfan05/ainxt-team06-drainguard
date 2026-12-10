import argparse
import contextlib
import io
import json
import os
import urllib.request
from pathlib import Path

from backend.env import load_env
from iot_simulator.live import run


def request(base_url, route, payload=None, key=""):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["X-Ingest-Key"] = key
    req = urllib.request.Request(
        base_url.rstrip("/") + route,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers=headers,
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.loads(response.read())


def verify(base_url, output):
    load_env()
    key = os.environ.get("DRAINGUARD_INGEST_KEY", "")
    if not key:
        raise RuntimeError("Configure the local ingest key before verification")
    baseline = request(base_url, "/api/v1/alerts?limit=200")
    existing = {alert["id"] for alert in baseline["alerts"]}
    samples = []
    with contextlib.redirect_stdout(io.StringIO()):
        run(
            profile="flow-demo",
            stage_seconds=15,
            interval=5,
            ticks=12,
            seed=7,
            sleep=lambda _: None,
            post_fn=samples.append,
        )
    snapshots = []
    previous_flow = 101.0
    stages = ["healthy", "minor", "major", "critical"]
    intensity_ranges = [(0.030, 0.033), (0.027, 0.033), (0.023, 0.027), (0.012, 0.0219)]
    for tick in range(12):
        fleet = samples[tick * 3 : (tick + 1) * 3]
        assert len({sample["timestamp"] for sample in fleet}) == 1
        for sample in fleet:
            result = request(base_url, "/api/v1/telemetry", sample, key)
            assert result["accepted"] is True, result
        snapshot = request(base_url, "/api/v1/snapshot")
        assets = {asset["asset_id"]: asset for asset in snapshot["assets"]}
        primary = assets["PUMP-01"]
        expected_stage = stages[tick // 3]
        assert primary["status"] == expected_stage, primary
        assert primary["expected_flow_lpm"] == 100.0, primary
        assert primary["expected_energy_wh_per_l"] == 0.033, primary
        lower, upper = intensity_ranges[tick // 3]
        assert lower <= primary["energy_wh_per_l"] <= upper, primary
        if expected_stage == "critical":
            assert "immediate" in primary["recommendation"].lower(), primary
        assert primary["actual_flow_lpm"] <= previous_flow, primary
        previous_flow = primary["actual_flow_lpm"]
        assert assets["PUMP-02"]["status"] == "healthy", assets["PUMP-02"]
        backup = assets["PUMP-03"]
        support = snapshot["backup_support"]
        critical = expected_stage == "critical"
        assert support["active"] is critical, support
        assert backup["pump_status"] == ("running" if critical else "standby"), backup
        assert backup["support_for"] == ("PUMP-01" if critical else None), backup
        snapshots.append({
            "tick": tick,
            "stage": primary["status"],
            "flow_lpm": primary["actual_flow_lpm"],
            "actual_wh_per_l": primary["energy_wh_per_l"],
            "expected_wh_per_l": primary["expected_energy_wh_per_l"],
            "backup_active": support["active"],
        })
    history = request(base_url, "/api/v1/assets/PUMP-01/history")
    assert all(row["expected_flow_lpm"] == 100.0 for row in history[-12:]), history[-12:]
    alerts = request(base_url, "/api/v1/alerts?limit=200")
    fresh = [
        alert for alert in alerts["alerts"]
        if alert["id"] not in existing and alert["kind"].startswith("flow_")
    ]
    assert len(fresh) == 3, fresh
    assert {alert["severity"] for alert in fresh} == {"minor", "major", "critical"}, fresh
    assert all(alert["source"] == "synthetic" for alert in fresh), fresh
    duplicate = request(base_url, "/api/v1/telemetry", samples[-3], key)
    assert duplicate["duplicate"] is True, duplicate
    after = request(base_url, "/api/v1/alerts?limit=200")
    assert {alert["id"] for alert in after["alerts"]} == {
        alert["id"] for alert in alerts["alerts"]
    }, "Duplicate telemetry created another alert"
    evidence = {
        "result": "PASS",
        "method": "Real HTTP ingest, snapshot, history and alert routes; no UI or SMTP mocks",
        "ticks": snapshots,
        "alerts": [
            {
                "id": alert["id"],
                "kind": alert["kind"],
                "severity": alert["severity"],
                "email_state": alert["email"]["state"],
                "email_error": alert["email"]["error"],
            }
            for alert in fresh
        ],
        "duplicate_rejected": True,
    }
    target = Path(output)
    if not target.parent.is_dir():
        raise RuntimeError("Evidence parent directory must already exist")
    target.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8002")
    parser.add_argument(
        "--output",
        default="C:/Users/DJ/Drainage/.workbuddy-ai/local/flow-api-evidence.json",
    )
    args = parser.parse_args()
    verify(args.url, args.output)

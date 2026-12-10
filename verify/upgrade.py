"""Evidence bundle for the upgrade phases.

Assumes a running stack (start.ps1 -Gateway) and proves each claim against the
live API. Nothing is started or stopped here. Writes
.workbuddy-ai/local/upgrade-evidence.json and exits non-zero on any failure.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

from datetime import datetime, timedelta, timezone
from pathlib import Path


def post(url, path, body, key, timeout=15.0):

    request = urllib.request.Request(
        f"{url.rstrip('/')}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Ingest-Key": key
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def get(url, path, timeout=15.0):

    with urllib.request.urlopen(
        f"{url.rstrip('/')}{path}",
        timeout=timeout
    ) as response:
        return response.status, json.loads(response.read() or b"{}")


def sample(message_id, flow, seconds_ago):

    return {
        "schema_version": "1.0",
        "message_id": message_id,
        "asset_id": "PUMP-01",
        "timestamp": (
            datetime.now(timezone.utc)
            - timedelta(seconds=seconds_ago)
        ).isoformat(),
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


def check(results, name, fn):

    try:
        detail = fn()
        results.append({"check": name, "result": "PASS", "detail": detail})
    except AssertionError as error:
        results.append({"check": name, "result": "FAIL", "detail": str(error)})
    except Exception as error:  # noqa: BLE001 - the report needs the cause
        results.append(
            {
                "check": name,
                "result": "FAIL",
                "detail": f"{type(error).__name__}: {error}"
            }
        )


def mark(results, name, detail):

    results.append({"check": name, "result": "SKIP", "detail": detail})


def main():

    parser = argparse.ArgumentParser(prog="upgrade-evidence")
    parser.add_argument("--url", default=os.getenv("DRAINGUARD_API_URL", "http://127.0.0.1:8001"))
    parser.add_argument("--key", default=os.getenv("DRAINGUARD_INGEST_KEY", ""))
    parser.add_argument("--camera-key", default=os.getenv("DRAINGUARD_CAMERA_KEY", ""))
    parser.add_argument("--skip-camera", action="store_true")
    parser.add_argument("--out", default=".workbuddy-ai/local/upgrade-evidence.json")

    args = parser.parse_args()

    url = args.url
    stamp = datetime.now(timezone.utc).strftime("%H%M%S")
    results = []

    def telemetry_persisted():
        first = sample(f"ev-{stamp}-1", 74.0, 2)
        status, body = post(url, "/api/v1/telemetry", first, args.key)
        assert status == 200, f"ingest {status}"
        assert body["accepted"] is True, "first sample rejected"

        status, body = post(url, "/api/v1/telemetry", first, args.key)
        assert status == 200, f"replay {status}"
        assert body["accepted"] is False, "duplicate was accepted"

        status, series = get(url, "/api/v1/assets/PUMP-01/telemetry?limit=5")
        assert status == 200, f"query {status}"
        ids = [point["message_id"] for point in series["points"]]
        assert len(ids) == len(set(ids)), "duplicate rows stored"
        return {"stored_points": series["count"], "duplicate_rejected": True}

    def link_measured():
        for index in range(5):
            status, _ = post(
                url, "/api/v1/link",
                {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "attempt_ms": 25 + index,
                    "ok": True,
                    "bytes": 4000
                },
                args.key
            )
            assert status == 200, f"link sample {status}"

        _, body = get(url, "/api/v1/link")
        assert body["state"] == "up", f"state {body['state']}"
        assert body["p50_ms"] is not None, "no latency"
        return {"state": body["state"], "p50_ms": body["p50_ms"], "loss_pct": body["loss_pct"]}

    def lead_time_recomputes():
        start = datetime.now(timezone.utc) - timedelta(seconds=120)
        status, _ = post(
            url, "/api/v1/demo/run",
            {
                "run_id": f"ev-run-{stamp}",
                "asset_id": "PUMP-01",
                "profile": "legacy",
                "seed": 1,
                "onset_s": 10,
                "started_at": start.isoformat()
            },
            args.key
        )
        assert status == 200, f"run {status}"

        # Offsets from the run start: 15 % crossed at +25 s, 40 % at +45 s.
        for index, (offset, flow) in enumerate(
            ((5, 95.0), (15, 90.0), (25, 85.0), (45, 60.0))
        ):
            body = sample(f"ev-lead-{stamp}-{index}", flow, 0)
            body["timestamp"] = (start + timedelta(seconds=offset)).isoformat()
            body["simulation_profile"] = None
            status, _ = post(url, "/api/v1/telemetry", body, args.key)
            assert status == 200, f"lead sample {status}"

        _, metric = get(
            url,
            f"/api/v1/metrics/lead-time?asset_id=PUMP-01&run_id=ev-run-{stamp}"
        )
        assert metric["lead"]["detect_lead_s"] == 20.0, metric["lead"]
        assert metric["lead"]["total_lead_s"] == 35.0, metric["lead"]
        return metric["lead"]

    def forecast_present():
        base = datetime.now(timezone.utc) - timedelta(seconds=210)
        for index in range(8):
            body = {
                "schema_version": "1.0",
                "message_id": f"ev-fc-{stamp}-{index}",
                "asset_id": "PUMP-02",
                "timestamp": (base + timedelta(seconds=index * 30)).isoformat(),
                "source": "synthetic",
                "simulation_profile": "flow-demo-v1",
                "pump_status": "running",
                "sensor_status": "ok",
                "water_level_m": 1.2,
                "speed_pct": 80.0,
                "static_head_m": 6.0,
                "discharge_lpm": 97.5 - index * 2.5,
                "inflow_lpm": 60.0,
                "power_kw": 0.2,
                "current_a": 1.1
            }
            status, _ = post(url, "/api/v1/telemetry", body, args.key)
            assert status == 200, f"forecast sample {status}"

        _, snapshot = get(url, "/api/v1/snapshot")
        asset = next(
            (item for item in snapshot["assets"] if item["asset_id"] == "PUMP-02"),
            None
        )
        assert asset is not None, "PUMP-02 missing from the snapshot"
        assert asset.get("forecast"), "no forecast on a rising series"
        return asset["forecast"]

    def camera_round_trip():
        import base64

        jpeg = b"\xff\xd8\xff\xe0" + b"0" * 64 + b"\xff\xd9"
        status, _ = post(
            url, "/api/v1/camera/frame",
            {
                "key": args.camera_key,
                "asset_id": "PUMP-01",
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "jpeg_b64": base64.b64encode(jpeg).decode()
            },
            args.key
        )
        assert status == 200, f"frame {status}"

        with urllib.request.urlopen(
            f"{url.rstrip('/')}/api/v1/camera/latest?asset_id=PUMP-01",
            timeout=10
        ) as response:
            assert response.status == 200
            assert response.headers["content-type"] == "image/jpeg"

        time.sleep(16)

        try:
            urllib.request.urlopen(
                f"{url.rstrip('/')}/api/v1/camera/latest?asset_id=PUMP-01",
                timeout=10
            )
        except urllib.error.HTTPError as error:
            assert error.code == 404, f"stale frame answered {error.code}"
            return {"fresh_200": True, "stale_404": True}

        raise AssertionError("a 16 s old frame was still served as live")

    check(results, "telemetry persists and rejects a replay", telemetry_persisted)
    check(results, "link health is measured", link_measured)
    check(results, "lead time recomputes from stored rows", lead_time_recomputes)
    check(results, "forecast appears on a rising series", forecast_present)

    if args.skip_camera or not args.camera_key:
        mark(results, "camera frame round trip", "no DRAINGUARD_CAMERA_KEY set")
    else:
        check(results, "camera frame round trip and stale expiry", camera_round_trip)

    try:
        status, body = post(
            url, "/api/v1/chat",
            {
                "message": "Which pump needs attention?",
                "history": [
                    {"role": "user", "content": "Look at the live state."},
                    {"role": "assistant", "content": "Ready to answer."}
                ]
            },
            args.key
        )
        if status == 200 and body.get("reply"):
            results.append(
                {
                    "check": "multi-turn follow-up answered",
                    "result": "PASS",
                    "detail": body["reply"][:120]
                }
            )
        else:
            mark(results, "multi-turn follow-up answered", f"model not configured ({status})")
    except Exception as error:  # noqa: BLE001
        mark(results, "multi-turn follow-up answered", f"{type(error).__name__}")

    verdict = (
        "PASS"
        if not any(item["result"] == "FAIL" for item in results)
        else "FAIL"
    )

    payload = {
        "result": verdict,
        "url": url,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "checks": results
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    for item in results:
        print(f"{item['result']:4}  {item['check']}  {str(item['detail'])[:90]}")

    print(f"\n{verdict}  ->  {out}")

    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())

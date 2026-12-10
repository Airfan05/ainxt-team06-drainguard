"""Bridge bench-rig serial/replay JSON lines to the DrainGuard ingest endpoint."""

import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from typing import Callable, Iterable


DEFAULT_URL = "http://127.0.0.1:8002"


def to_telemetry(line: str) -> dict | None:
    try:
        sample = json.loads(line)
    except (TypeError, ValueError):
        return None
    if not isinstance(sample, dict):
        return None
    t_ms = sample.get("t_ms")
    flow = sample.get("flow_lpm")
    if not isinstance(t_ms, (int, float)) or isinstance(t_ms, bool):
        return None
    if not isinstance(flow, (int, float)) or isinstance(flow, bool):
        return None
    return {
        "message_id": "bench-" + str(t_ms),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "asset_id": "PUMP-01",
        "source": "bench",
        "simulation_profile": None,
        "pump_status": "running",
        "sensor_status": "ok",
        "discharge_lpm": flow,
        "inflow_lpm": None,
        "water_level_m": None,
        "speed_pct": None,
        "static_head_m": None,
        "power_kw": None,
        "current_a": None,
    }


def post(url: str, payload: dict, key: str, timeout: float = 10.0) -> None:
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/v1/telemetry",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Ingest-Key": key,
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        response.read()


def run(lines: Iterable[str], post_fn: Callable[[dict], None]) -> int:
    for line in lines:
        payload = to_telemetry(line)
        if payload is None:
            print(f"skipping malformed line: {line.strip()[:80]}", file=sys.stderr)
            continue
        try:
            post_fn(payload)
        except Exception as error:
            print(f"post failed: {error}", file=sys.stderr)
            return 1
    return 0


def _port_lines(port: str) -> Iterable[str]:
    try:
        import serial
    except ImportError:
        print("pyserial is required for --port (pip install pyserial)", file=sys.stderr)
        raise SystemExit(2)
    with serial.Serial(port, 9600, timeout=10.0) as device:
        while True:
            raw = device.readline()
            if raw:
                yield raw.decode("utf-8", errors="replace")


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="firmware.bridge",
        description="Forward bench-rig JSON lines to DrainGuard telemetry ingest.",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--port", help="serial port, e.g. COM5")
    source.add_argument("--replay", help="captured .jsonl file to replay")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument(
        "--key",
        default=None,
        help="ingest key (default: $DRAINGUARD_INGEST_KEY)",
    )
    args = parser.parse_args()

    key = args.key or os.environ.get("DRAINGUARD_INGEST_KEY", "")

    if args.replay is not None:
        with open(args.replay, encoding="utf-8") as handle:
            lines = list(handle)
    else:
        lines = _port_lines(args.port)

    return run(lines, lambda payload: post(args.url, payload, key))


if __name__ == "__main__":
    raise SystemExit(main())

"""Live synthetic telemetry feed for the DrainGuard ingest endpoint."""

import argparse
import itertools
import json
import os
import random
import time
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from iot_simulator.generate import healthy_flow

from backend.env import load_env


DEFAULT_URL = "http://localhost:8001"

WEAR_PER_TICK = 0.012
SENSOR_DROPOUT = 0.02


@dataclass
class PumpSim:
    asset_id: str
    mode: str
    onset_tick: int | None = None
    deficit: float = 0.0

    def sample(self, rng: random.Random, tick: int) -> dict:

        if self.onset_tick is not None and tick >= self.onset_tick:
            self.deficit = min(1.0, self.deficit + WEAR_PER_TICK)

        level = round(rng.uniform(0.7, 1.3), 3)
        head = round(rng.uniform(2.4, 3.6), 3)
        inflow = round(rng.uniform(50.0, 60.0), 2)

        speed = 0.0
        flow = 0.0
        power = 0.0
        current = 0.0
        missing = False

        if self.mode == "running":

            speed = round(rng.uniform(85.0, 100.0), 2)

            predicted = healthy_flow(level, speed, head)

            delta = rng.normalvariate(0.0, 0.5)
            missing = rng.random() < SENSOR_DROPOUT

            flow = round(
                max(0.0, predicted * (1.0 - self.deficit) + delta),
                3
            )

            power = round(1.5 + 0.4 * self.deficit, 4)
            current = round(3.0 + 0.6 * self.deficit, 3)

        return {
            "schema_version": "1.0",
            "message_id": str(uuid.uuid4()),
            "asset_id": self.asset_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source": "synthetic",
            "pump_status": self.mode,
            "sensor_status": "missing" if missing else "ok",
            "water_level_m": level,
            "speed_pct": speed,
            "static_head_m": head,
            "discharge_lpm": None if missing else flow,
            "inflow_lpm": inflow,
            "power_kw": power,
            "current_a": current,
        }


def build_pumps(
    rng: random.Random,
    interval: float,
    onset: float | None = None
) -> list[PumpSim]:

    if interval <= 0:
        raise ValueError("interval must be positive")

    if onset is None:
        onset = rng.uniform(20.0, 60.0)

    return [
        PumpSim(
            "PUMP-01",
            "running",
            onset_tick=max(1, round(onset / interval))
        ),
        PumpSim("PUMP-02", "running"),
        PumpSim("PUMP-03", "standby"),
    ]


def post(
    url: str,
    payload: dict,
    key: str,
    timeout: float = 10.0
) -> None:

    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/v1/telemetry",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Ingest-Key": key
        },
        method="POST"
    )

    with urllib.request.urlopen(request, timeout=timeout) as response:
        response.read()


def line(
    tick: int,
    interval: float,
    pump: PumpSim,
    payload: dict
) -> str:

    predicted = (
        healthy_flow(
            payload["water_level_m"],
            payload["speed_pct"],
            payload["static_head_m"]
        )
        if payload["pump_status"] == "running"
        else 0.0
    )

    flow = payload["discharge_lpm"]

    return (
        f"{tick * interval:g}s {pump.asset_id} "
        f"flow {'--' if flow is None else f'{flow:.1f}'}/{predicted:.1f} lpm "
        f"deficit {pump.deficit * 100:.1f}% {payload['pump_status']}"
    )


def run(
    *,
    url: str = DEFAULT_URL,
    interval: float = 5.0,
    seed: int | None = None,
    key: str = "",
    ticks: int | None = None,
    onset: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    post_fn: Callable[[dict], None] | None = None
) -> int:

    rng = random.Random(seed)
    pumps = build_pumps(rng, interval, onset)

    send = (
        post_fn
        if post_fn is not None
        else lambda payload: post(url, payload, key)
    )

    sent = 0
    tick = 0
    started = time.monotonic()

    try:

        for tick in itertools.count():

            if ticks is not None and tick >= ticks:
                break

            delay = started + tick * interval - time.monotonic()

            if delay > 0:
                sleep(delay)

            for pump in pumps:

                payload = pump.sample(rng, tick)

                try:
                    send(payload)
                except OSError as error:
                    print(f"{pump.asset_id} post failed: {error}")
                    continue

                sent += 1
                print(line(tick, interval, pump, payload))

    except KeyboardInterrupt:
        pass

    print(f"stopped after {tick} ticks, {sent} samples posted")

    return tick


def main() -> int:

    load_env()

    parser = argparse.ArgumentParser(
        prog="iot_simulator.live",
        description="Post synthetic pump telemetry to DrainGuard."
    )

    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument(
        "--key",
        default=None,
        help="ingest key (default: $DRAINGUARD_INGEST_KEY)"
    )
    parser.add_argument("--ticks", type=int, default=None)
    parser.add_argument(
        "--onset",
        type=float,
        default=None,
        help="seconds before PUMP-01 starts wearing (default: random 20-60)"
    )

    args = parser.parse_args()

    run(
        url=args.url,
        interval=args.interval,
        seed=args.seed,
        key=args.key or os.environ.get("DRAINGUARD_INGEST_KEY", ""),
        ticks=args.ticks,
        onset=args.onset
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

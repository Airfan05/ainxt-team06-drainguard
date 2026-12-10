"""Live synthetic telemetry feed for the DrainGuard ingest endpoint."""

import argparse
import itertools
import json
import math
import os
import random
import time
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from iot_simulator.generate import (
    current_from_power,
    healthy_flow,
    healthy_power,
)

from backend.env import load_env


DEFAULT_URL = "http://localhost:8001"

STORM_START = 40
STORM_PERIOD = 60
STORM_TICKS = 8

FLOW_PROFILE = "flow-demo-v1"


@dataclass(frozen=True)
class FlowStage:
    name: str
    start_lpm: float
    end_lpm: float
    energy_wh_per_l: tuple[float, float]


FLOW_STAGES = (
    FlowStage("healthy", 100.0, 80.5, (0.030, 0.033)),
    FlowStage("minor", 79.5, 60.0, (0.027, 0.033)),
    FlowStage("major", 59.5, 40.0, (0.023, 0.027)),
    FlowStage("critical", 39.5, 20.0, (0.012, 0.0219)),
)


@dataclass
class FlowFleet:
    interval: float
    stage_seconds: float = 60.0
    stage_ticks: int = field(init=False)
    tick: int = field(init=False, default=0)
    previous_flow: float = field(init=False, default=100.0)
    pinned: str | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        for name, value in (
            ("interval", self.interval), ("stage_seconds", self.stage_seconds)
        ):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        self.stage_ticks = max(1, math.ceil(self.stage_seconds / self.interval))

    def pin(self, stage: str | None) -> None:
        if stage is None:
            self.pinned = None
            return
        names = [s.name for s in FLOW_STAGES]
        if stage not in names:
            raise ValueError("stage must be one of " + ", ".join(names))
        self.pinned = stage
        index = names.index(stage)
        self.tick = index * self.stage_ticks
        self.previous_flow = FLOW_STAGES[index].start_lpm

    def sample(self, rng: random.Random) -> list[dict]:
        cycle_tick = self.tick % (len(FLOW_STAGES) * self.stage_ticks)
        stage_index, stage_tick = divmod(cycle_tick, self.stage_ticks)
        stage = FLOW_STAGES[stage_index]
        if cycle_tick == 0 and self.pinned is None:
            self.previous_flow = stage.start_lpm

        progress = stage_tick / max(1, self.stage_ticks - 1)
        flow = stage.start_lpm + (stage.end_lpm - stage.start_lpm) * progress
        if 0 < stage_tick < self.stage_ticks - 1:
            flow += rng.uniform(-0.25, 0.25)
        flow = round(
            max(stage.end_lpm, min(stage.start_lpm, flow, self.previous_flow)),
            3
        )
        self.previous_flow = flow

        supporting = stage.name == "critical"
        timestamp = datetime.now(timezone.utc).isoformat()
        rows = [
            self._payload(rng, "PUMP-01", timestamp, flow, stage),
            self._payload(
                rng, "PUMP-02", timestamp, round(rng.uniform(80.0, 100.0), 3),
                FLOW_STAGES[0]
            ),
            self._payload(
                rng, "PUMP-03", timestamp,
                round(rng.uniform(80.0, 100.0), 3) if supporting else 0.0,
                FLOW_STAGES[0], supporting=supporting, standby=not supporting
            ),
        ]
        if self.pinned is None:
            self.tick += 1
        else:
            self.tick = (
                self.tick // self.stage_ticks * self.stage_ticks
                + min(self.tick % self.stage_ticks + 1, self.stage_ticks - 1)
            )
        return rows


    @staticmethod
    def _payload(
        rng: random.Random,
        asset_id: str,
        timestamp: str,
        flow: float,
        stage: FlowStage,
        *,
        supporting: bool = False,
        standby: bool = False
    ) -> dict:
        intensity = 0.0 if standby else rng.uniform(*stage.energy_wh_per_l)
        power = round(intensity * 60 * flow / 1000, 9)
        payload = {
            "schema_version": "1.0",
            "message_id": str(uuid.uuid4()),
            "asset_id": asset_id,
            "timestamp": timestamp,
            "source": "synthetic",
            "simulation_profile": FLOW_PROFILE,
            "pump_status": "standby" if standby else "running",
            "sensor_status": "ok",
            "water_level_m": 1.0,
            "speed_pct": 0.0 if standby else 100.0,
            "static_head_m": 3.0,
            "discharge_lpm": flow,
            "inflow_lpm": 0.0 if standby else 55.0,
            "power_kw": power,
            "current_a": round(current_from_power(power), 6),
        }
        if supporting:
            payload["support_for"] = "PUMP-01"
        return payload


def fetch_scenario(url: str, timeout: float = 10.0) -> str:
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/v1/demo/scenario",
        method="GET"
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read())
    scenario = payload.get("scenario", "auto")
    return scenario if isinstance(scenario, str) else "auto"


@dataclass
class Phase:
    mode: str
    ticks: int
    wear: float = 0.0
    sensor: str = "ok"
    fouling: float = 0.0


@dataclass
class PumpSim:
    asset_id: str
    phases: list[Phase]
    index: int = 0
    deficit: float = 0.0
    elapsed: int = 0

    def sample(self, rng: random.Random, tick: int) -> dict:

        phase = self.phases[self.index]

        if self.elapsed >= phase.ticks:
            self.index = (self.index + 1) % len(self.phases)
            self.elapsed = 0
            phase = self.phases[self.index]

            # A phase without wear is healthy, recovered or stopped.
            if phase.wear == 0:
                self.deficit = 0.0

        self.elapsed += 1
        self.deficit = min(1.0, self.deficit + phase.wear)

        level, inflow = conditions(rng, tick)
        head = round(rng.uniform(2.4, 3.6), 3)

        speed = 0.0
        flow = 0.0
        power = 0.0
        current = 0.0
        missing = phase.sensor == "missing"

        if phase.mode == "running":

            speed = round(rng.uniform(85.0, 100.0), 2)

            predicted = healthy_flow(level, speed, head)

            flow = round(
                max(
                    0.0,
                    predicted * (1.0 - self.deficit)
                    + rng.normalvariate(0.0, 0.5)
                ),
                3
            )

            # A dead flow sensor does not stop the motor drawing power.
            power = round(
                healthy_power(flow, head)
                * (1.0 + 0.25 * self.deficit)
                * (1.0 + phase.fouling),
                4
            )

            current = round(current_from_power(power), 3)

        return {
            "schema_version": "1.0",
            "message_id": str(uuid.uuid4()),
            "asset_id": self.asset_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source": "synthetic",
            "pump_status": phase.mode,
            "sensor_status": "missing" if missing else "ok",
            "water_level_m": level,
            "speed_pct": speed,
            "static_head_m": head,
            "discharge_lpm": None if missing else flow,
            "inflow_lpm": inflow,
            "power_kw": power,
            "current_a": current,
        }


def conditions(rng: random.Random, tick: int) -> tuple[float, float]:

    if (
        tick >= STORM_START
        and (tick - STORM_START) % STORM_PERIOD < STORM_TICKS
    ):
        return (
            round(rng.uniform(1.30, 1.45), 3),
            round(rng.uniform(140.0, 150.0), 2)
        )

    return (
        round(rng.uniform(0.7, 1.3), 3),
        round(rng.uniform(50.0, 60.0), 2)
    )


def build_pumps(
    rng: random.Random,
    interval: float,
    onset: float | None = None
) -> list[PumpSim]:

    if interval <= 0:
        raise ValueError("interval must be positive")

    if onset is None:
        onset = rng.uniform(20.0, 60.0)

    healthy = max(1, round(onset / interval))

    return [
        PumpSim("PUMP-01", [
            Phase("running", healthy),
            Phase("running", 26, wear=0.012),
            Phase("running", 10),
            Phase("running", 30, wear=0.012),
            Phase("running", 6, wear=0.75),
        ]),
        PumpSim("PUMP-02", [
            Phase("running", 16),
            Phase("running", 6, sensor="missing"),
            Phase("running", 10),
            Phase("running", 20, fouling=0.45),
        ]),
        PumpSim("PUMP-03", [
            Phase("standby", 10),
            Phase("running", 18),
            Phase("off", 6),
        ]),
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


def post_link(
    url: str,
    key: str,
    attempt_ms: float,
    ok: bool,
    bytes_sent: int,
    label: str | None,
    timeout: float = 10.0
) -> None:
    """One measured uplink attempt, so the dashboard can show a real number."""

    body = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "attempt_ms": max(0.0, round(attempt_ms, 1)),
        "ok": ok,
        "bytes": int(bytes_sent),
        "path_label": label or None
    }

    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/v1/link",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Ingest-Key": key
        },
        method="POST"
    )

    with urllib.request.urlopen(request, timeout=timeout) as response:
        response.read()


def post_run(url, key, run_id, profile, seed, onset_s, started_at, timeout=10.0):
    body = {
        "run_id": run_id,
        "asset_id": "PUMP-01",
        "profile": profile,
        "seed": seed,
        "onset_s": onset_s,
        "started_at": started_at
    }
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/v1/demo/run",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Ingest-Key": key},
        method="POST"
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        response.read()


def end_run(url, key, run_id, timeout=10.0):
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/v1/demo/run/{run_id}/end",
        data=b"{}",
        headers={"Content-Type": "application/json", "X-Ingest-Key": key},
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
    run_id: str | None = None,
    profile: str = "legacy",
    stage_seconds: float = 60.0,
    sleep: Callable[[float], None] = time.sleep,
    post_fn: Callable[[dict], None] | None = None
) -> int:

    rng = random.Random(seed)
    fleet = None
    pumps = []
    if profile == "flow-demo":
        fleet = FlowFleet(interval, stage_seconds)
    elif profile == "legacy":
        pumps = build_pumps(rng, interval, onset)
    else:
        raise ValueError("profile must be flow-demo or legacy")

    send = (
        post_fn
        if post_fn is not None
        else lambda payload: post(url, payload, key)
    )

    if run_id and post_fn is None:
        try:
            post_run(
                url, key, run_id, profile, seed, onset,
                datetime.now(timezone.utc).isoformat()
            )
        except OSError as error:
            print(f"run record failed: {error}")

    sent = 0
    tick = 0
    bench_mode = False
    started = time.monotonic()

    try:

        for tick in itertools.count():

            if ticks is not None and tick >= ticks:
                break

            delay = started + tick * interval - time.monotonic()

            if delay > 0:
                sleep(delay)

            if fleet is not None and post_fn is None:
                try:
                    scenario = fetch_scenario(url)
                except OSError:
                    scenario = None
                bench_mode = scenario == "bench"

                if scenario == "auto":
                    if fleet.pinned is not None:
                        fleet.pin(None)
                        print("resumed automatic progression", flush=True)
                elif scenario in (s.name for s in FLOW_STAGES):
                    if fleet.pinned != scenario:
                        fleet.pin(scenario)
                        print(f"pinned scenario {scenario}", flush=True)

            samples = (
                ((None, payload) for payload in fleet.sample(rng))
                if fleet is not None
                else ((pump, pump.sample(rng, tick)) for pump in pumps)
            )
            tick_bytes = 0
            tick_ok = True
            tick_started = time.monotonic()
            for pump, payload in samples:

                # The bench rig is feeding PUMP-01 through the bridge.
                if bench_mode and payload["asset_id"] == "PUMP-01":
                    continue

                try:
                    send(payload)
                    tick_bytes += len(json.dumps(payload))
                except OSError as error:
                    tick_ok = False
                    print(f"{payload['asset_id']} post failed: {error}")
                    continue

                sent += 1
                if pump is None:
                    print(
                        f"{tick * interval:g}s {payload['asset_id']} "
                        f"flow {payload['discharge_lpm']:.1f} lpm "
                        f"{payload['pump_status']} synthetic {FLOW_PROFILE}"
                    )
                else:
                    print(line(tick, interval, pump, payload))

            if post_fn is None:
                try:
                    post_link(
                        url,
                        key,
                        (time.monotonic() - tick_started) * 1000,
                        tick_ok,
                        tick_bytes,
                        os.getenv("DRAINGUARD_LINK_LABEL")
                    )
                except OSError:
                    pass

    except KeyboardInterrupt:
        pass

    if run_id and post_fn is None:
        try:
            end_run(url, key, run_id)
        except OSError:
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
        "--run-id",
        default=None,
        help="record this run's ground truth for lead-time metrics"
    )
    parser.add_argument(
        "--profile", choices=("flow-demo", "legacy"), default="flow-demo"
    )
    parser.add_argument(
        "--stage-seconds", type=float, default=60.0,
        help="duration of each flow-demo stage in seconds (default: 60)"
    )
    parser.add_argument(
        "--onset",
        type=float,
        default=None,
        help=(
            "legacy only: seconds before PUMP-01 starts wearing, replacing its first "
            "healthy phase (default: random 20-60)"
        )
    )

    args = parser.parse_args()

    run(
        url=args.url,
        interval=args.interval,
        seed=args.seed,
        key=args.key or os.environ.get("DRAINGUARD_INGEST_KEY", ""),
        ticks=args.ticks,
        onset=args.onset,
        run_id=args.run_id,
        profile=args.profile,
        stage_seconds=args.stage_seconds
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

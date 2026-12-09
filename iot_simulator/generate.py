"""Synthetic telemetry for the DrainGuard demo.

Simulates three basement drainage pumps over 14 days. The pump
figures below are illustrative, not taken from a datasheet:

    Duty point        ~100 L/min against ~3 m head
    Hydraulic power   1000 * 9.81 * (100 / 60000) * 3 ~= 49 W
    Efficiency        ~25 % wire-to-water (small sump pump)
    Electrical input  ~0.20 kW, 230 V single-phase, pf ~0.80
    Current           0.20 kW / (230 V * 0.80) ~= 1.1 A
    Energy intensity  ~0.033 Wh/L when healthy
"""

from datetime import datetime, timedelta, timezone

import numpy as np

from backend.schemas import Telemetry


SCENARIOS = (
    "healthy",
    "deterioration",
    "storm",
    "startup",
    "sensor_fault",
    "repaired",
)

RATED_POWER_KW = 0.20
SUPPLY_VOLTAGE_V = 230.0
POWER_FACTOR = 0.80

# Sump water level, in metres above the pump inlet. The upper
# limit keeps readings inside the model's 0.5-1.5 m range.
NORMAL_LEVEL_M = 0.95
LEVEL_RISE_PER_OVERLOAD = 0.6
MIN_LEVEL_M = 0.6
MAX_LEVEL_M = 1.45

NORMAL_INFLOW_LPM = 55.0
STORM_INFLOW_LPM = 135.0


def healthy_flow(level, speed, head):
    """Flow a healthy pump should deliver (illustrative curve)."""
    return max(
        0.0,
        100 * speed / 100 + 12 * (level - 1) - 7 * (head - 3),
    )


# 0.20 kW at the 100 L/min, 3 m duty point above, so the power
# model agrees with replay() and the README figures.
POWER_PER_LPM_M = RATED_POWER_KW / (100 * 3)


def healthy_power(flow_lpm, head_m, efficiency=1.0):
    """Input power for a flow/head point (illustrative model)."""
    return max(
        0.0,
        POWER_PER_LPM_M * flow_lpm * head_m / efficiency
    )


def power_targets(X, seed=42, sigma=0.02):

    rng = np.random.default_rng(seed)

    values = np.array([
        healthy_power(healthy_flow(*row), row[2])
        for row in X
    ])

    return values + rng.normal(0, sigma, len(values))


def current_from_power(power_kw, pf=POWER_FACTOR):
    """Single-phase current: I = P / (V * pf)."""
    if power_kw <= 0:
        return 0.0
    return power_kw * 1000 / (SUPPLY_VOLTAGE_V * pf)


def sump_level(inflow, outflow, rng):
    """Water sits near normal while the pump keeps up, and builds
    up when more water comes in than the pump can remove."""
    overload = max(0.0, inflow / max(outflow, 1.0) - 1)
    level = (
        NORMAL_LEVEL_M
        + LEVEL_RISE_PER_OVERLOAD * overload
        + float(rng.normal(0, 0.05))
    )
    return float(np.clip(level, MIN_LEVEL_M, MAX_LEVEL_M))


def training_data(seed=42, n=1200):
    rng = np.random.default_rng(seed)

    X = np.column_stack((
        rng.uniform(0.5, 1.5, n),   # water level (m)
        rng.uniform(70, 100, n),    # speed (%)
        rng.uniform(2, 4, n),       # static head (m)
    ))
    y = np.array([healthy_flow(*row) for row in X])
    y += rng.normal(0, 1.2, n)

    return X, y


def replay(scenario="deterioration", days=14):
    if scenario not in SCENARIOS:
        raise ValueError("Unknown scenario")

    rng = np.random.default_rng(2026)
    end = datetime.now(timezone.utc)

    for day in range(days):
        timestamp = end - timedelta(days=days - 1 - day)
        last_day = day == days - 1
        storm_day = scenario == "storm" and day >= days - 2

        for asset in ("PUMP-01", "PUMP-02", "PUMP-03"):
            speed = 100.0
            head = 3.0
            status = "running"
            sensor = "ok"

            # Rain reaches every running pump's sump.
            inflow = STORM_INFLOW_LPM if storm_day else NORMAL_INFLOW_LPM

            # factor: 1.0 = healthy, lower = less flow.
            # extra_load: extra input power from bearing/seal
            # friction, so a worn pump moves less water but
            # draws more power (up to ~+8 % at ~37 % flow loss).
            factor = 1.0
            extra_load = 0.0

            if asset == "PUMP-01" and scenario in ("deterioration", "repaired"):
                factor = max(0.5, 1 - max(0, day - 4) * 0.041)

                if scenario == "repaired" and day >= days - 2:
                    factor = 1.0

                extra_load = 0.22 * (1 - factor)

            capacity = healthy_flow(NORMAL_LEVEL_M, speed, head) * factor
            level = sump_level(inflow, capacity, rng)
            expected = healthy_flow(level, speed, head)

            flow = expected * factor + float(rng.normal(0, 0.5))
            power = (
                RATED_POWER_KW
                * (1 + extra_load)
                * (1 + float(rng.normal(0, 0.01)))
            )
            pf = POWER_FACTOR - 0.03 * (1 - factor)

            if asset == "PUMP-01" and last_day:
                if scenario == "startup":
                    flow *= 0.6  # one transient low reading
                elif scenario == "sensor_fault":
                    sensor = "missing"
                    flow = None

            if asset == "PUMP-03":
                # Standby pump: not running, so nothing to measure.
                status = "standby"
                speed = 0.0
                flow = 0.0
                power = 0.0
                inflow = 0.0
                level = NORMAL_LEVEL_M

            yield Telemetry(
                message_id=f"{scenario}-{asset}-{day}",
                asset_id=asset,
                timestamp=timestamp,
                source="synthetic",
                pump_status=status,
                sensor_status=sensor,
                water_level_m=round(level, 3),
                speed_pct=speed,
                static_head_m=head,
                discharge_lpm=None if flow is None else round(max(0.0, flow), 3),
                inflow_lpm=inflow,
                power_kw=round(power, 4),
                current_a=round(current_from_power(power, pf), 3),
            )

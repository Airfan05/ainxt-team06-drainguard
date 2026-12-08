from datetime import datetime, timedelta, timezone

import numpy as np

from backend.schemas import Telemetry


SCENARIOS = (
    "healthy",
    "deterioration",
    "storm",
    "startup",
    "sensor_fault",
    "repaired"
)


def healthy_flow(level, speed, head):

    # Illustrative synthetic model.
    # Not a manufacturer-validated pump curve.

    return max(
        0.0,
        100 * speed / 100
        + 12 * (level - 1)
        - 7 * (head - 3)
    )


POWER_PER_LPM_M = 0.0057


def healthy_power(flow_lpm, head_m, efficiency=1.0):

    # Illustrative synthetic model.
    # Nominal 88 lpm at 3 m head draws about 1.5 kW.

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


def training_data(seed=42, n=1200):

    rng = np.random.default_rng(seed)

    X = np.column_stack((
        rng.uniform(0.5, 1.5, n),
        rng.uniform(70, 100, n),
        rng.uniform(2, 4, n)
    ))

    y = np.array([
        healthy_flow(*row)
        for row in X
    ])

    y += rng.normal(0, 1.2, n)

    return X, y


def replay(
    scenario="deterioration",
    days=14
):

    if scenario not in SCENARIOS:
        raise ValueError("Unknown scenario")

    rng = np.random.default_rng(2026)

    end = datetime.now(timezone.utc)

    for day in range(days):

        timestamp = end - timedelta(
            days=days - 1 - day
        )

        for asset in (
            "PUMP-01",
            "PUMP-02",
            "PUMP-03"
        ):

            level = float(
                rng.uniform(0.85, 1.15)
            )

            speed = 100.0
            head = 3.0

            expected = healthy_flow(
                level,
                speed,
                head
            )

            flow = expected + float(
                rng.normal(0, 0.5)
            )

            power = 1.5
            current = 3.0
            inflow = 55.0

            status = "running"
            sensor = "ok"

            if asset == "PUMP-01":

                if scenario in (
                    "deterioration",
                    "repaired"
                ):

                    factor = (
                        1 - max(0, day - 4) * 0.041
                    )

                    if (
                        scenario == "repaired"
                        and day >= days - 2
                    ):
                        factor = 1

                    flow *= max(0.5, factor)

                    power = (
                        1.5 + 0.1 * (1 - factor) / 0.37
                    )

                elif (
                    scenario == "storm"
                    and day >= days - 2
                ):

                    inflow = 135.0

                elif (
                    scenario == "startup"
                    and day == days - 1
                ):

                    flow *= 0.6

                elif (
                    scenario == "sensor_fault"
                    and day == days - 1
                ):

                    sensor = "missing"
                    flow = None

            if asset == "PUMP-03":

                status = "standby"
                speed = 0.0
                flow = 0.0
                power = 0.0
                current = 0.0

            yield Telemetry(

                message_id=(
                    f"{scenario}-{asset}-{day}"
                ),

                asset_id=asset,
                timestamp=timestamp,

                source="synthetic",
                pump_status=status,
                sensor_status=sensor,

                water_level_m=level,
                speed_pct=speed,
                static_head_m=head,

                discharge_lpm=(
                    None
                    if flow is None
                    else round(flow, 3)
                ),

                inflow_lpm=inflow,
                power_kw=round(power, 4),
                current_a=current
            )

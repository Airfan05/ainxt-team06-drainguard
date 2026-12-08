from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error

from iot_simulator.generate import training_data


class Baseline:

    def __init__(self):

        X, y = training_data(seed=42)

        self.model = RandomForestRegressor(
            n_estimators=80,
            min_samples_leaf=3,
            random_state=42,
            n_jobs=1
        )

        self.model.fit(X, y)

        X_test, y_test = training_data(
            seed=77,
            n=300
        )

        predictions = self.model.predict(X_test)

        self.synthetic_mae_lpm = round(
            float(
                mean_absolute_error(
                    y_test,
                    predictions
                )
            ),
            3
        )

    def predict(self, t):

        if (
            t.sensor_status != "ok"
            or t.pump_status != "running"
        ):
            return None

        x = (
            t.water_level_m,
            t.speed_pct,
            t.static_head_m
        )

        if any(v is None for v in x):
            return None

        # Reject inputs outside the training domain.
        if not (
            0.5 <= x[0] <= 1.5
            and 70 <= x[1] <= 100
            and 2 <= x[2] <= 4
        ):
            return None

        return round(
            float(self.model.predict([x])[0]),
            3
        )


def evaluate(history, baseline):

    t = history[-1]

    expected = baseline.predict(t)
    actual = t.discharge_lpm

    deficit = None

    if (
        expected is not None
        and actual is not None
        and expected > 0
    ):

        deficit = round(
            max(
                0,
                (expected - actual)
                / expected * 100
            ),
            2
        )

    intensity = None

    if (
        t.power_kw is not None
        and actual is not None
        and actual > 0
    ):

        intensity = round(
            t.power_kw * 1000 / (60 * actual),
            4
        )

    consecutive = 0

    for row in reversed(history):

        e = baseline.predict(row)

        if (
            e is None
            or row.discharge_lpm is None
            or e <= 0
            or (e - row.discharge_lpm) / e < 0.15
        ):
            break

        consecutive += 1

    # Illustrative prototype thresholds.
    # Three consecutive abnormal observations
    # are required before a maintenance warning.

    if t.sensor_status != "ok":

        status = "unknown"

        action = (
            "Verify sensor readings before "
            "diagnosing equipment."
        )

    elif t.pump_status != "running":

        status = (
            "standby"
            if t.pump_status == "standby"
            else "off"
        )

        action = (
            "Verify readiness. Performance "
            "has not been assessed."
        )

    elif deficit is None:

        status = "unknown"

        action = (
            "Operating point outside model domain "
            "or required input missing."
        )

    elif consecutive >= 3:

        status = "maintenance"

        action = (
            "Sustained performance deterioration. "
            "Inspect pump and discharge path. "
            "Exact cause not confirmed."
        )

    elif (
        t.inflow_lpm is not None
        and actual is not None
        and t.inflow_lpm > actual
        and deficit < 15
    ):

        status = "capacity_exceeded"

        action = (
            "Review incoming water and available "
            "drainage capacity."
        )

    elif deficit >= 15:

        status = "watch"

        action = (
            "Recheck sustained deviation. One "
            "observation is not sufficient."
        )

    else:

        status = "healthy"

        action = "Continue routine monitoring."

    return {
        "asset_id": t.asset_id,
        "expected_flow_lpm": expected,
        "actual_flow_lpm": actual,
        "deficit_pct": deficit,
        "energy_wh_per_l": intensity,
        "consecutive_deficit_samples": consecutive,
        "status": status,
        "recommendation": action,
        "model_version": "synthetic-rf-v1",
        "source": t.source,
        "timestamp": t.timestamp.isoformat()
    }

"""Forecast refuses anything that is not one trend, and never touches the alert path."""

from datetime import datetime, timedelta, timezone

from backend import main
from backend.alerts import Monitor, PolicyConfig
from backend.forecast import forecast, theil_sen_per_minute
from backend.store import Store
from backend.flow_profile import evaluate_flow
from backend.schemas import Telemetry

import pytest


START = datetime(2026, 5, 1, 9, 0, tzinfo=timezone.utc)


def rows(deficits, interval=30):

    built = []

    for index, deficit in enumerate(deficits):

        built.append(
            Telemetry.model_construct(
                message_id=f"f{index}",
                asset_id="PUMP-01",
                timestamp=START + timedelta(seconds=index * interval),
                source="synthetic",
                pump_status="running",
                sensor_status="ok",
                discharge_lpm=100.0 * (1 - deficit / 100.0),
                water_level_m=1.2,
                speed_pct=80.0,
                static_head_m=6.0,
                power_kw=0.2,
                current_a=1.1
            )
        )

    return built


def test_exact_linear_series_matches_the_arithmetic():

    # 10 -> 45 % over 8 samples, 30 s apart: 5 points per 0.5 min = 10 %/min.
    series = rows([10 + index * 5 for index in range(8)])

    result = forecast(series)

    assert result is not None
    assert result["slope_pct_per_min"] == 10.0
    assert result["deficit_pct"] == 45.0
    # Already past the 40 % target.
    assert result["eta_breach_min"] == 0.0
    assert result["eta_failure_min"] == 1.5
    assert result["n"] == 8


def test_rising_but_below_target_reports_a_plausible_eta():

    series = rows([2.5 * index for index in range(8)])

    result = forecast(series)

    assert result is not None
    assert result["slope_pct_per_min"] == pytest.approx(5.0, abs=0.01)
    # 17.5 % now, 22.5 points to go at 5 %/min.
    assert result["eta_breach_min"] == pytest.approx(4.5, abs=0.1)
    assert result["eta_breach_min_low"] <= result["eta_breach_min"]
    assert result["eta_breach_min_high"] >= result["eta_breach_min"]


def test_flat_noisy_series_is_refused():

    series = rows([20, 21, 19, 20, 22, 18, 20, 21, 19, 20])

    assert forecast(series) is None


def test_a_plateau_at_zero_is_refused():

    assert forecast(rows([0] * 10)) is None


def test_recovery_inside_the_window_is_refused():

    series = rows([10, 20, 30, 45, 50, 30, 25, 20])

    assert forecast(series) is None


def test_too_few_samples_or_too_short_a_span_is_refused():

    assert forecast(rows([5, 10, 15])) is None
    assert forecast(rows([5 * index for index in range(8)], interval=5)) is None


def test_theil_sen_ignores_one_bad_sample():

    points = [
        (START + timedelta(seconds=index * 30), index * 5.0)
        for index in range(8)
    ]

    clean = theil_sen_per_minute(points)

    dirty = list(points)
    dirty[3] = (dirty[3][0], 90.0)

    assert dirty is not None
    assert theil_sen_per_minute(dirty) == pytest.approx(clean, abs=0.5)


def test_forecast_does_not_change_the_monitor_output(tmp_path):

    store = Store(str(tmp_path / "regression.db"))
    monitor = Monitor(
        store,
        type("Q", (), {"enqueue": lambda self, alert: None})(),
        PolicyConfig(cooldown_s=0),
        type("A", (), {"note": lambda self, alert: None})()
    )

    sample = rows([30])[0]

    before = list(monitor.observe(sample, evaluate_flow(sample)))

    forecast([sample] * 10)

    after = list(monitor.observe(sample, evaluate_flow(sample)))

    assert [alert["kind"] for alert in before] == [
        alert["kind"] for alert in after
    ]

    store.close()

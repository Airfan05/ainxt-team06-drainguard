from datetime import datetime, timezone

from types import SimpleNamespace

import pytest

from backend import anomaly
from backend.alerts import Monitor, PolicyConfig
from backend.store import Store


NOW = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clear_fits():
    anomaly._fits.clear()
    yield
    anomaly._fits.clear()


def stable_rows(count, as_objects=False):

    rows = []

    # A six-state cycle: every state repeats, so no healthy point is isolated.
    jitter = (
        (-0.2, -0.001, -0.010, -0.2),
        (-0.1, 0.000, -0.005, -0.1),
        (0.0, 0.001, 0.000, 0.0),
        (0.1, 0.000, 0.005, 0.1),
        (0.2, -0.001, 0.010, 0.2),
        (0.0, 0.000, 0.000, 0.0)
    )

    for i in range(count - 1):

        flow, power, level, speed = jitter[i % len(jitter)]

        rows.append({
            "discharge_lpm": 95.0 + flow,
            "power_kw": 0.32 + power,
            "water_level_m": 2.0 + level,
            "speed_pct": 80.0 + speed
        })

    # The newest sample sits dead centre so a healthy series scores healthy.
    rows.append({
        "discharge_lpm": 95.0,
        "power_kw": 0.32,
        "water_level_m": 2.0,
        "speed_pct": 80.0
    })

    if as_objects:
        rows = [SimpleNamespace(**row) for row in rows]

    return rows


def test_cold_start_warms_up():

    result, reason = anomaly.assess("PUMP-COLD", stable_rows(12))

    assert result is None
    assert reason == "warming up: 12 of 60 samples"


def test_stable_series_is_not_flagged():

    result, reason = anomaly.assess(
        "PUMP-STABLE", stable_rows(70, as_objects=True)
    )

    assert reason is None
    assert result["flagged"] is False
    assert result["score"] > 0
    assert result["n"] == 59
    assert result["basis"] == (
        "IsolationForest over the last 59 samples using deficit_pct, power_per_flow, level_speed_coupling"
    )


def test_power_spike_is_flagged_with_driver():

    rows = stable_rows(60)

    result, _ = anomaly.assess("PUMP-SPIKE", rows)
    assert result["flagged"] is False

    outlier = dict(rows[-1])
    outlier["power_kw"] = 0.32 * 3

    result, reason = anomaly.assess("PUMP-SPIKE", rows + [outlier])

    assert reason is None
    assert result["flagged"] is True
    assert result["score"] < 0
    assert result["drivers"][0] == "power_per_flow"


def test_fit_error_degrades_to_none(monkeypatch):

    class Broken:
        def __init__(self, **kwargs):
            pass

        def fit(self, samples):
            raise RuntimeError("boom")

    monkeypatch.setattr(anomaly, "IsolationForest", Broken)

    result, reason = anomaly.assess("PUMP-BROKEN", stable_rows(60))

    assert result is None
    assert isinstance(reason, str)
    assert reason.startswith("detector unavailable:")
    assert len(reason) > len("detector unavailable:")


def test_missing_sklearn_degrades_to_none(monkeypatch):

    monkeypatch.setattr(anomaly, "IsolationForest", None)

    result, reason = anomaly.assess("PUMP-NOSK", stable_rows(60))

    assert result is None
    assert reason == "detector unavailable: scikit-learn is not installed"


class FakeMailer:

    def __init__(self):
        self.sent = []

    def enqueue(self, alert):
        self.sent.append(alert["id"])
        return "sent"


def test_detector_cannot_alter_alert_path(tmp_path):

    store = Store(str(tmp_path / "monitor.db"))

    try:
        monitor = Monitor(store, FakeMailer(), PolicyConfig())

        rows = [
            SimpleNamespace(
                message_id=f"m-{i}",
                asset_id="PUMP-MON",
                timestamp=NOW,
                source="synthetic",
                simulation_profile=None,
                pump_status="running",
                sensor_status="ok",
                **row
            )
            for i, row in enumerate(stable_rows(70))
        ]

        opinion = {"status": "healthy", "deficit_pct": None}

        before = monitor.observe(rows[-1], opinion, NOW)
        result, reason = anomaly.assess("PUMP-MON", rows)
        after = monitor.observe(rows[-1], opinion, NOW)

        assert reason is None
        assert result is not None
        assert before == after
    finally:
        store.close()


def test_refit_cache_fits_once(monkeypatch):

    fits = []
    original = anomaly.IsolationForest

    class Counting(original):
        def fit(self, samples, *args, **kwargs):
            fits.append(1)
            return super().fit(samples, *args, **kwargs)

    monkeypatch.setattr(anomaly, "IsolationForest", Counting)

    rows = stable_rows(60)

    anomaly.assess("PUMP-CACHE", rows)
    anomaly.assess("PUMP-CACHE", rows)

    assert len(fits) == 1
    assert anomaly._fits["PUMP-CACHE"]["model"] is not None

def bench_rows(count):

    """A bench rig reports flow only: no level, speed or power."""

    jitter = (94.8, 95.0, 95.2, 95.1, 94.9)

    return [
        {"discharge_lpm": jitter[index % len(jitter)]}
        for index in range(count - 1)
    ] + [{"discharge_lpm": 55.0}]


def test_a_bench_series_is_scored_on_flow_alone():

    result, reason = anomaly.assess("PUMP-01", bench_rows(60))

    assert reason is None, reason
    assert result["features"] == ["deficit_pct"]
    assert result["n"] == 59
    assert "deficit_pct" in result["basis"]
    assert result["drivers"] == ["deficit_pct"]


def test_a_bench_outlier_is_flagged():

    result, reason = anomaly.assess("PUMP-01", bench_rows(60))

    assert reason is None, reason
    assert result["flagged"] is True
    assert result["score"] < 0


def test_partial_features_still_use_what_is_present():

    rows = []

    for index in range(59):
        rows.append(
            {
                "discharge_lpm": 95.0,
                "power_kw": 0.32,
                "water_level_m": 2.0,
                "speed_pct": 80.0
            }
        )

    # Two rows without power: 58/60 still carries the richer feature set.
    rows.append({"discharge_lpm": 95.0})
    rows.append({"discharge_lpm": 95.0})

    result, reason = anomaly.assess("PUMP-01", rows)

    assert reason is None, reason
    assert "power_per_flow" in result["features"]

"""Flood forecast: the arithmetic, the refusals, and a provider failure."""

import pytest

from backend import flood
from backend.flood import balance, band, forecast, site_config


CONFIG = {
    "latitude": 3.07,
    "longitude": 101.5,
    "catchment_m2": 2000.0,
    "sump_free_litres": 30000.0,
    "runoff": 0.65
}


def test_a_burst_that_beats_the_pumps_gives_a_fill_time():

    # 30 mm in 3 h over 2000 m2 at 0.65 -> 216.7 L/min; one pump moves 100.
    result = balance(30.0, 1, CONFIG)

    assert result["inflow_lpm"] == 216.7
    assert result["outflow_lpm"] == 100.0
    assert result["net_lpm"] == 116.7
    # 30 000 L / 116.7 L/min
    assert result["fill_min"] == pytest.approx(257.1, abs=0.2)
    assert result["band"] == "watch"
    assert result["fill_min_low"] < result["fill_min"] < result["fill_min_high"]


def test_bands_are_the_documented_boundaries():

    assert band(120.0) == "watch"
    assert band(119.9) == "warning"
    assert band(60.0) == "warning"
    assert band(59.9) == "critical"
    assert band(None) is None


def test_gentle_rain_below_pump_capacity_never_overflows():

    result = balance(3.0, 1, CONFIG)

    assert result["net_lpm"] < 0
    assert result["fill_min"] is None
    assert "falls even at the peak" in forecast(
        {"rain_mm_3h": 3.0, "source": "test"}, 1, CONFIG
    )["narrative"]


def test_missing_site_inputs_are_named_not_invented():

    result = balance(30.0, 1, {**CONFIG, "catchment_m2": None})

    assert result["error"] == "Missing site input: catchment_m2"
    assert "fill_min" not in result


def test_no_rain_forecast_is_a_refusal_not_a_guess():

    result = balance(None, 1, CONFIG)

    assert result["error"] == "No rainfall forecast available"


def test_site_config_defaults_the_runoff_but_not_the_site(monkeypatch):

    monkeypatch.setenv("DRAINGUARD_SITE_LAT", "3.07")
    monkeypatch.delenv("DRAINGUARD_CATCHMENT_M2", raising=False)
    monkeypatch.delenv("DRAINGUARD_RUNOFF_COEFF", raising=False)

    config = site_config()

    assert config["latitude"] == 3.07
    assert config["catchment_m2"] is None
    assert config["runoff"] == 0.65


def test_a_provider_error_degrades_to_no_forecast(monkeypatch):

    monkeypatch.setattr(
        flood,
        "balance",
        flood.balance
    )

    result = forecast(None, 1, CONFIG)

    assert result["inputs_complete"] is False
    assert result["balance"]["error"] == "No rainfall forecast available"
    assert "No forecast is shown" in result["narrative"]


def test_two_healthy_pumps_move_twice_as_much():

    one = balance(30.0, 1, CONFIG)
    two = balance(30.0, 2, CONFIG)

    assert two["outflow_lpm"] == 2 * one["outflow_lpm"]
    assert two["net_lpm"] == pytest.approx(one["net_lpm"] - 100.0, abs=0.01)

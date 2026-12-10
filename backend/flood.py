"""Rain-driven flood forecast: a linear water balance, no hydrology model.

Every number is computed here. The narrative may only quote these fields.
"""

import os

from datetime import datetime, timezone


DEFAULT_RUNOFF = 0.65
RUNOFF_LOW = 0.45
RUNOFF_HIGH = 0.80
RAIN_UNCERTAINTY = 0.30

WATCH_MIN = 120.0
WARNING_MIN = 60.0

FORMULA = (
    "inflow = rain_mm_3h / 3 * catchment_m2 * runoff / 60; "
    "net = inflow - outflow; fill_min = sump_free_litres / net"
)


def site_config(env=None):

    source = env if env is not None else os.environ

    def number(name, cast=float):

        raw = source.get(name)

        if raw is None or str(raw).strip() == "":
            return None

        try:
            return cast(raw)
        except ValueError:
            return None

    return {
        "latitude": number("DRAINGUARD_SITE_LAT"),
        "longitude": number("DRAINGUARD_SITE_LON"),
        "catchment_m2": number("DRAINGUARD_CATCHMENT_M2"),
        "sump_free_litres": number("DRAINGUARD_SUMP_FREE_LITRES"),
        "runoff": number("DRAINGUARD_RUNOFF_COEFF") or DEFAULT_RUNOFF
    }


def band(fill_min):

    if fill_min is None:
        return None

    if fill_min >= WATCH_MIN:
        return "watch"

    if fill_min >= WARNING_MIN:
        return "warning"

    return "critical"


def balance(rain_mm_3h, healthy_pumps, config, pump_lpm=100.0):

    """Return the computed balance, or a reason why it cannot be computed."""

    missing = [
        name for name in ("catchment_m2", "sump_free_litres")
        if not config.get(name)
    ]

    if missing:
        return {
            "error": f"Missing site input: {', '.join(missing)}",
            "assumptions": []
        }

    if rain_mm_3h is None:
        return {
            "error": "No rainfall forecast available",
            "assumptions": []
        }

    runoff = config.get("runoff") or DEFAULT_RUNOFF

    inflow = round(
        float(rain_mm_3h) / 3.0 * float(config["catchment_m2"]) * runoff / 60.0,
        1
    )

    outflow = round(float(healthy_pumps) * pump_lpm, 1)
    net = round(inflow - outflow, 1)
    free = float(config["sump_free_litres"])

    def fill(rain_factor, runoff_value):

        local_inflow = (
            float(rain_mm_3h) * rain_factor / 3.0
            * float(config["catchment_m2"]) * runoff_value / 60.0
        )
        local_net = local_inflow - outflow

        if local_net <= 0:
            return None

        return round(free / local_net, 1)

    fill_min = fill(1.0, runoff)
    low = fill(1.0 + RAIN_UNCERTAINTY, RUNOFF_HIGH)
    high = fill(1.0 - RAIN_UNCERTAINTY, RUNOFF_LOW)

    return {
        "inflow_lpm": inflow,
        "outflow_lpm": outflow,
        "net_lpm": net,
        "fill_min": fill_min,
        "fill_min_low": low,
        "fill_min_high": high,
        "band": band(fill_min),
        "rain_mm_3h": round(float(rain_mm_3h), 2),
        "healthy_pumps": healthy_pumps,
        "assumptions": [
            {
                "name": "runoff_coefficient",
                "value": runoff,
                "range": [RUNOFF_LOW, RUNOFF_HIGH],
                "kind": "assumed"
            },
            {
                "name": "rain_uncertainty",
                "value": RAIN_UNCERTAINTY,
                "kind": "assumed"
            },
            {
                "name": "catchment_m2",
                "value": config["catchment_m2"],
                "kind": "assumed"
            },
            {
                "name": "sump_free_litres",
                "value": free,
                "kind": "assumed"
            },
            {
                "name": "pump_lpm_each",
                "value": pump_lpm,
                "kind": "measured"
            }
        ],
        "formula": FORMULA,
        "model_note": "linear water balance, not a hydrology model"
    }


def narrative(computed, rain):

    if computed.get("error"):
        return computed["error"] + ". No forecast is shown."

    fill = computed["fill_min"]

    if fill is None:
        return (
            f"Inflow {computed['inflow_lpm']} L/min is below the "
            f"{computed['outflow_lpm']} L/min the pumps can move, so the sump "
            f"falls even at the peak of this forecast."
        )

    return (
        f"Inflow {computed['inflow_lpm']} L/min against "
        f"{computed['outflow_lpm']} L/min of pumping. The sump reaches overflow "
        f"in {fill} min ({computed['fill_min_low']} to "
        f"{computed['fill_min_high']}), band {computed['band']}. "
        f"Rain source: {rain.get('source')}."
    )


def forecast(rain, healthy_pumps, config, pump_lpm=100.0):

    computed = balance(
        None if rain is None else rain.get("rain_mm_3h"),
        healthy_pumps,
        config,
        pump_lpm
    )

    return {
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "rain": rain,
        "balance": computed,
        "narrative": narrative(computed, rain or {}),
        "inputs_complete": not computed.get("error")
    }

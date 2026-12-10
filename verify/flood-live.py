"""Live provider check for the flood forecast.

Exits non-zero when Open-Meteo is unreachable, so a demo never claims a number it
did not fetch. Run: python verify/flood-live.py
"""

import argparse
import json
import os
import sys

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import weather  # noqa: E402
from backend.flood import balance, forecast, site_config  # noqa: E402


def main():

    parser = argparse.ArgumentParser(prog="flood-live")
    parser.add_argument("--lat", type=float, default=float(os.getenv("DRAINGUARD_SITE_LAT", "3.139")))
    parser.add_argument("--lon", type=float, default=float(os.getenv("DRAINGUARD_SITE_LON", "101.687")))
    parser.add_argument("--catchment", type=float, default=float(os.getenv("DRAINGUARD_CATCHMENT_M2", "2000")))
    parser.add_argument("--sump", type=float, default=float(os.getenv("DRAINGUARD_SUMP_FREE_LITRES", "30000")))
    parser.add_argument("--pumps", type=int, default=1)

    args = parser.parse_args()

    rain = weather.rain_nowcast(args.lat, args.lon)

    if rain is None:
        print(json.dumps({"result": "FAIL", "reason": "no rainfall forecast returned"}))
        return 1

    print(
        json.dumps(
            {
                "rain_mm_3h": rain["rain_mm_3h"],
                "source": rain["source"],
                "fetched_at": rain["fetched_at"]
            }
        )
    )

    history = None
    try:
        history = weather.rain_history(args.lat, args.lon)
    except Exception as error:  # noqa: BLE001 - reported, not hidden
        print(json.dumps({"history_error": str(error)[:120]}))

    river = None
    try:
        river = weather.river_forecast(args.lat, args.lon)
    except Exception as error:  # noqa: BLE001
        print(json.dumps({"river_error": str(error)[:120]}))

    config = site_config(
        {
            "DRAINGUARD_SITE_LAT": str(args.lat),
            "DRAINGUARD_SITE_LON": str(args.lon),
            "DRAINGUARD_CATCHMENT_M2": str(args.catchment),
            "DRAINGUARD_SUMP_FREE_LITRES": str(args.sump)
        }
    )

    result = forecast(rain, args.pumps, config)

    print(json.dumps(result["balance"], indent=2))
    print(result["narrative"])

    if result["balance"].get("fill_min") is not None:
        print(json.dumps({"result": "PASS", "fill_min": result["balance"]["fill_min"]}))
        return 0

    # A dry forecast is a valid answer, not a failure; the arithmetic ran.
    if result["balance"].get("net_lpm") is not None and result["balance"]["net_lpm"] <= 0:
        print(json.dumps({"result": "PASS", "note": "dry: inflow below pump capacity"}))
        return 0

    print(json.dumps({"result": "FAIL", "balance": result["balance"].get("error")}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

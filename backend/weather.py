"""Weather and river data for the flood forecast.

One place to swap the provider. Open-Meteo needs no key; a billed Google key can
replace these two functions without touching the water balance.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from datetime import datetime, timedelta, timezone


FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FLOOD_URL = "https://flood-api.open-meteo.com/v1/flood"

TIMEOUT_S = 8.0


def _get(url, params):

    query = urllib.parse.urlencode(params, safe=",")

    with urllib.request.urlopen(
        f"{url}?{query}",
        timeout=TIMEOUT_S
    ) as response:
        return json.loads(response.read())


def rain_nowcast(latitude, longitude, hours=6):

    """Heaviest three-hour rain total in the next `hours`, in mm."""

    body = _get(
        FORECAST_URL,
        {
            "latitude": latitude,
            "longitude": longitude,
            "hourly": "precipitation",
            "forecast_days": 2,
            "timezone": "UTC"
        }
    )

    hourly = body.get("hourly") or {}
    times = hourly.get("time") or []
    rain = hourly.get("precipitation") or []

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    window = [
        (moment, mm)
        for moment, mm in zip(times, rain)
        if moment and mm is not None
        and now <= datetime.fromisoformat(moment).replace(tzinfo=timezone.utc)
        < now + timedelta(hours=hours)
    ]

    if not window:
        return None

    values = [mm for _, mm in window]
    windows = [
        sum(values[index:index + 3])
        for index in range(max(1, len(values) - 2))
    ]

    return {
        "rain_mm_3h": round(max(windows), 2),
        "hours_considered": hours,
        "source": "open-meteo forecast",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "kind": "forecast"
    }


def rain_history(latitude, longitude, days=7):

    end = datetime.now(timezone.utc).date() - timedelta(days=1)
    start = end - timedelta(days=days)

    body = _get(
        ARCHIVE_URL,
        {
            "latitude": latitude,
            "longitude": longitude,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "daily": "precipitation_sum",
            "timezone": "UTC"
        }
    )

    daily = body.get("daily") or {}
    values = [value for value in (daily.get("precipitation_sum") or []) if value is not None]

    if not values:
        return None

    return {
        "rain_mm_7d": round(sum(values), 2),
        "wet_days": sum(1 for value in values if value >= 1.0),
        "source": "open-meteo archive",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "kind": "measured"
    }


def river_forecast(latitude, longitude, days=3):

    body = _get(
        FLOOD_URL,
        {
            "latitude": latitude,
            "longitude": longitude,
            "daily": "river_discharge",
            "forecast_days": days
        }
    )

    daily = body.get("daily") or {}
    values = [value for value in (daily.get("river_discharge") or []) if value is not None]

    if not values:
        return None

    return {
        "river_discharge_m3s": round(max(values), 2),
        "source": "open-meteo glofas",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "kind": "forecast"
    }

"""Time-to-failure forecast.

A Theil-Sen slope on the deficit series: the median of all pairwise slopes, so a
single bad sample cannot move it. It refuses rather than guessing whenever the
series does not describe one trend.
"""

from datetime import datetime


DEFAULT_BREACH_PCT = 40.0
FAILURE_DEFICIT_PCT = 60.0
MIN_SAMPLES = 8
WINDOW = 40
MIN_SPAN_S = 120.0
REPAIR_DROP_PCT = 20.0


def _value(row, name):

    if isinstance(row, dict):
        return row.get(name)

    return getattr(row, name, None)


def _moment(row):

    value = _value(row, "timestamp")

    if value is None:
        value = _value(row, "ts")

    if isinstance(value, datetime):
        return value

    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _median(values):

    ordered = sorted(values)
    middle = len(ordered) // 2

    if len(ordered) % 2:
        return ordered[middle]

    return (ordered[middle - 1] + ordered[middle]) / 2


def deficit_pct(flow, expected=100.0):

    if flow is None:
        return None

    return round(max(0.0, (expected - float(flow)) / expected * 100), 2)


def series_of(rows):

    points = []

    for row in rows:

        moment = _moment(row)
        flow = _value(row, "discharge_lpm")

        if moment is None or flow is None:
            continue

        points.append((moment, deficit_pct(flow)))

    points.sort(key=lambda point: point[0])

    return points


def theil_sen_per_minute(points):

    slopes = []

    for left in range(len(points)):
        for right in range(left + 1, len(points)):

            span = (points[right][0] - points[left][0]).total_seconds() / 60.0

            if span <= 0:
                continue

            slopes.append(
                (points[right][1] - points[left][1]) / span
            )

    if not slopes:
        return None

    return _median(slopes)


def forecast(rows, breach_pct=DEFAULT_BREACH_PCT):

    points = series_of(rows)[-WINDOW:]

    if len(points) < MIN_SAMPLES:
        return None

    span = (points[-1][0] - points[0][0]).total_seconds()

    if span < MIN_SPAN_S:
        return None

    deficits = [point[1] for point in points]
    current = deficits[-1]

    # A repair inside the window breaks the single-trend assumption.
    if max(deficits) - current > REPAIR_DROP_PCT:
        return None

    slope = theil_sen_per_minute(points)

    if slope is None or slope <= 0:
        return None

    def minutes_to(target):

        if current >= target:
            return 0.0

        return round((target - current) / slope, 1)

    # Residual spread widens the range: a straight line fits better than a curve.
    intercept = _median([
        deficit - slope * ((point[0] - points[0][0]).total_seconds() / 60.0)
        for point, deficit in zip(points, deficits)
    ])

    residuals = [
        abs(
            deficit
            - (
                intercept
                + slope * ((point[0] - points[0][0]).total_seconds() / 60.0)
            )
        )
        for point, deficit in zip(points, deficits)
    ]

    spread = _median(residuals)

    low_slope = slope + spread / max(1.0, span / 60.0)
    high_slope = max(0.01, slope - spread / max(1.0, span / 60.0))

    def range_to(target):

        if current >= target:
            return 0.0, 0.0

        gap = target - current

        return (
            round(gap / low_slope, 1),
            round(gap / high_slope, 1)
        )

    eta_low, eta_high = range_to(breach_pct)

    return {
        "slope_pct_per_min": round(slope, 2),
        "deficit_pct": current,
        "target_pct": breach_pct,
        "eta_breach_min": minutes_to(breach_pct),
        "eta_breach_min_low": eta_low,
        "eta_breach_min_high": eta_high,
        "eta_failure_min": minutes_to(FAILURE_DEFICIT_PCT),
        "n": len(points),
        "span_s": round(span, 1),
        "basis": "linear extrapolation, Theil-Sen over the stored deficit series"
    }

"""Detection lead time, recomputed from the stored series.

The simulator posts the run's ground truth (when wear started), because only it
knows. Everything else is derived here, so a third party can recompute the same
number from the same rows.
"""

import os

from datetime import datetime, timezone


DETECT_PCT = float(os.getenv("DRAINGUARD_LEAD_DETECT_PCT", "15"))
BREACH_PCT = float(os.getenv("DRAINGUARD_LEAD_BREACH_PCT", "40"))
FAILURE_DEFICIT_PCT = 60.0


def _moment(value):

    if value is None:
        return None

    if isinstance(value, datetime):
        return value

    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def deficit_pct(discharge_lpm, expected_lpm=100.0):

    if discharge_lpm is None:
        return None

    return round(
        max(0.0, (expected_lpm - float(discharge_lpm)) / expected_lpm * 100),
        2
    )


def first_crossing(rows, threshold):

    for row in rows:

        deficit = deficit_pct(row.get("discharge_lpm"))

        if deficit is not None and deficit >= threshold:
            return row, _moment(row.get("ts"))

    return None, None


def lead_time(rows, run=None):

    """rows: stored telemetry, oldest first. run: {onset_s, started_at, ...}."""

    chain = [row for row in rows if row.get("discharge_lpm") is not None]

    detect_row, detect_at = first_crossing(chain, DETECT_PCT)
    breach_row, breach_at = first_crossing(chain, BREACH_PCT)

    onset_at = None

    if run:

        started = _moment(run.get("started_at"))
        onset_s = run.get("onset_s")

        if started is not None and onset_s is not None:
            from datetime import timedelta
            onset_at = started + timedelta(seconds=float(onset_s))

    def seconds_between(later, earlier):

        if later is None or earlier is None:
            return None

        return round((later - earlier).total_seconds(), 1)

    samples_between = 0

    if detect_at is not None and onset_at is not None:
        samples_between = sum(
            1 for row in chain
            if (moment := _moment(row.get("ts"))) is not None
            and onset_at <= moment < detect_at
        )

    return {
        "onset_at": onset_at.isoformat() if onset_at else None,
        "detect_at": detect_at.isoformat() if detect_at else None,
        "breach_at": breach_at.isoformat() if breach_at else None,
        "detect_lead_s": seconds_between(breach_at, detect_at),
        "total_lead_s": seconds_between(breach_at, onset_at),
        "samples_between": samples_between,
        "reached_breach": breach_at is not None,
        "detect_pct": DETECT_PCT,
        "breach_pct": BREACH_PCT,
        "sample_count": len(chain),
        "profile": (run or {}).get("profile"),
        "run_id": (run or {}).get("run_id")
    }

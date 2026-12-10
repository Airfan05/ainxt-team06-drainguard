"""Measured uplink health for the remote inspection path.

Nothing here claims a link technology: it measures attempts and reports them.
The path label is operator-declared and is never evidence on its own.
"""

from collections import deque
from datetime import datetime


CAPACITY = 60


def percentile(values, fraction):

    if not values:
        return None

    ordered = sorted(values)

    if len(ordered) == 1:
        return ordered[0]

    index = int(round((len(ordered) - 1) * fraction))
    index = max(0, min(len(ordered) - 1, index))

    return ordered[index]


def _moment(value):

    if value is None:
        return None

    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


class LinkMeter:

    def __init__(self, capacity=CAPACITY):

        self.samples = deque(maxlen=capacity)

    def clear(self):

        self.samples.clear()

    def observe(self, ts, rtt_ms, ok, bytes_sent=0, path_label=None):

        self.samples.append(
            {
                "ts": ts,
                "rtt_ms": rtt_ms,
                "ok": bool(ok),
                "bytes": int(bytes_sent or 0),
                "path_label": path_label
            }
        )

    def summary(self):

        rows = list(self.samples)

        if not rows:
            return {
                "state": "down",
                "p50_ms": None,
                "p95_ms": None,
                "jitter_ms": None,
                "loss_pct": None,
                "kbps": None,
                "samples": 0,
                "last_at": None,
                "path_label": None
            }

        good = [row for row in rows if row["ok"]]
        rtts = [
            row["rtt_ms"] for row in good
            if row["rtt_ms"] is not None
        ]

        loss_pct = round(
            100.0 * (len(rows) - len(good)) / len(rows),
            1
        )

        jitter = None

        if len(rtts) > 1:

            deltas = [
                abs(rtts[index] - rtts[index - 1])
                for index in range(1, len(rtts))
            ]

            jitter = round(sum(deltas) / len(deltas), 1)

        first = _moment(rows[0]["ts"])
        last = _moment(rows[-1]["ts"])

        span = (
            (last - first).total_seconds()
            if first is not None and last is not None
            else None
        )

        kbps = None

        if span is not None and span > 0:
            kbps = round(
                sum(row["bytes"] for row in rows) * 8 / span / 1000,
                1
            )

        p50 = percentile(rtts, 0.5)
        p95 = percentile(rtts, 0.95)

        window = rows[-5:]

        if not any(row["ok"] for row in window):
            state = "down"
        elif (
            all(row["ok"] for row in window)
            and (p95 is None or p95 <= 500)
        ):
            state = "up"
        elif loss_pct > 10 or (p95 is not None and p95 > 500):
            state = "degraded"
        else:
            state = "down"

        label = next(
            (
                row["path_label"] for row in reversed(rows)
                if row["path_label"]
            ),
            None
        )

        return {
            "state": state,
            "p50_ms": p50,
            "p95_ms": p95,
            "jitter_ms": jitter,
            "loss_pct": loss_pct,
            "kbps": kbps,
            "samples": len(rows),
            "last_at": rows[-1]["ts"],
            "path_label": label
        }

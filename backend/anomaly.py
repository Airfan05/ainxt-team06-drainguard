"""Unusual-pattern detector.

One IsolationForest per asset over its own stored telemetry, annotation only: it
scores but never acts. A cold asset gets a warming-up reason, never a score from
a half-warm model. The feature set is whatever the asset actually reports, so a
bench rig with only a flow reading is still scored instead of silently skipped.
"""

import threading
import time

try:
    from sklearn.ensemble import IsolationForest
except ImportError:  # pragma: no cover - optional dependency
    IsolationForest = None


WARMUP = 60
REFIT_SECONDS = 60.0
PRESENT_SHARE = 0.9

FEATURES = ("deficit_pct", "power_per_flow", "level_speed_coupling")

EPSILON = 1e-9

_fits = {}
_lock = threading.Lock()


def _value(row, name):

    if isinstance(row, dict):
        return row.get(name)

    return getattr(row, name, None)


def _median(values):

    ordered = sorted(values)
    middle = len(ordered) // 2

    if len(ordered) % 2:
        return ordered[middle]

    return (ordered[middle - 1] + ordered[middle]) / 2


def _features(row):
    """Only the features this sample can actually provide."""

    flow = _value(row, "discharge_lpm")
    power = _value(row, "power_kw")
    level = _value(row, "water_level_m")
    speed = _value(row, "speed_pct")

    if flow is None or float(flow) <= 0:
        return None

    values = {"deficit_pct": (100.0 - float(flow)) / 100.0 * 100.0}

    if power is not None:
        values["power_per_flow"] = float(power) * 1000.0 / float(flow)

    if level is not None and speed is not None:
        values["level_speed_coupling"] = float(level) * float(speed)

    return values


def _select(window):

    if not window:
        return []

    needed = PRESENT_SHARE * len(window)

    return [
        name for name in FEATURES
        if sum(1 for sample in window if name in sample) >= needed
    ]


def _matrix(window, features):

    return [
        [sample[name] for name in features]
        for sample in window
        if all(name in sample for name in features)
    ]


def _fit(asset_id, matrix, features, now):

    medians = [
        _median([row[axis] for row in matrix])
        for axis in range(len(features))
    ]

    mads = [
        _median([abs(row[axis] - medians[axis]) for row in matrix])
        for axis in range(len(features))
    ]

    # Recentring on the window median keeps slow drift from looking unusual.
    centred = [
        [row[axis] - medians[axis] for axis in range(len(features))]
        for row in matrix
    ]

    model = IsolationForest(
        n_estimators=100,
        contamination="auto",
        random_state=7
    )

    model.fit(centred)

    _fits[asset_id] = {
        "model": model,
        "medians": medians,
        "mads": mads,
        "features": list(features),
        "fitted_at": now
    }


def assess(asset_id, rows):

    usable = []

    for row in rows:

        sample = _features(row)

        if sample is not None:
            usable.append(sample)

    if len(usable) < WARMUP:
        return None, f"warming up: {len(usable)} of {WARMUP} samples"

    if IsolationForest is None:
        return None, "detector unavailable: scikit-learn is not installed"

    window = usable[-WARMUP:]
    features = _select(window)

    if not features:
        return None, "no usable features in the stored samples"

    matrix = _matrix(window, features)

    # Score the newest point against the baseline, not against a distribution
    # that already contains it: one outlier in a 60-point fit trains the model
    # to accept it.
    baseline = matrix[:-1]

    if len(baseline) < WARMUP // 2:
        return None, f"warming up: {len(matrix)} of {WARMUP} complete samples"

    newest = next(
        (
            sample for sample in reversed(usable)
            if all(name in sample for name in features)
        ),
        None
    )

    if newest is None:
        return None, f"warming up: no complete sample with {', '.join(features)}"

    now = time.monotonic()

    # The snapshot runs in FastAPI's thread pool: two polls could otherwise
    # fit at the same time and read a half-written entry.
    with _lock:

        entry = _fits.get(asset_id)

        if (
            entry is None
            or entry["features"] != features
            or now - entry["fitted_at"] >= REFIT_SECONDS
        ):

            try:
                _fit(asset_id, baseline, features, now)
            except Exception as exc:
                return None, f"detector unavailable: {exc}"

            entry = _fits[asset_id]

        medians = entry["medians"]
        mads = entry["mads"]

        vector = [newest[name] - medians[axis] for axis, name in enumerate(features)]

        try:
            score = float(entry["model"].decision_function([vector])[0])
        except Exception as exc:
            return None, f"detector unavailable: {exc}"

    ranked = sorted(
        range(len(features)),
        key=lambda axis: abs(newest[features[axis]] - medians[axis])
        / (mads[axis] + EPSILON),
        reverse=True
    )

    return {
        "score": round(score, 4),
        "flagged": score < 0,
        "drivers": [features[axis] for axis in ranked[:2]],
        "n": len(baseline),
        "features": list(features),
        "basis": (
            "IsolationForest over the last "
            f"{len(baseline)} samples using {', '.join(features)}"
        )
    }, None

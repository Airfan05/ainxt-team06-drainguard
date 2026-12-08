import os

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from backend.store import Store


KINDS = (
    "equipment_degraded",
    "equipment_failed",
    "equipment_stopped",
    "sensor_fault",
    "telemetry_stale"
)

SEVERITY = {
    "equipment_degraded": "warning",
    "equipment_failed": "critical",
    "equipment_stopped": "critical",
    "sensor_fault": "warning",
    "telemetry_stale": "warning"
}


@dataclass(frozen=True)
class PolicyConfig:
    confirm_samples: int = 3
    clear_samples: int = 6
    cooldown_s: int = 300
    failure_deficit_pct: float = 60.0
    stale_s: int = 30

    @classmethod
    def from_env(cls):

        return cls(
            confirm_samples=int(
                os.getenv("DRAINGUARD_CONFIRM_SAMPLES", "3")
            ),
            clear_samples=int(
                os.getenv("DRAINGUARD_CLEAR_SAMPLES", "6")
            ),
            cooldown_s=int(
                os.getenv("DRAINGUARD_ALERT_COOLDOWN_S", "300")
            ),
            failure_deficit_pct=float(
                os.getenv("DRAINGUARD_FAILURE_DEFICIT_PCT", "60")
            ),
            stale_s=int(
                os.getenv("DRAINGUARD_STALE_SECONDS", "30")
            )
        )


class Monitor:
    """Turns per-sample opinions into confirmed, deduplicated alerts."""

    def __init__(self, store: Store, mailer, config=None):

        self.store = store
        self.mailer = mailer
        self.config = config or PolicyConfig()
        self.seen = {}

    def observe(self, telemetry, result, now=None):

        now = now or datetime.now(timezone.utc)

        asset = telemetry.asset_id

        state = self.store.load_state(asset) or new_state()

        state["last_seen"] = now.isoformat()
        self.seen[asset] = now

        qualifying = self.qualify(telemetry, result, state)
        alerts = []

        if (
            state.get("kinds", {})
            .get("telemetry_stale", {})
            .get("state") == "firing"
        ):
            advance(state, "telemetry_stale", False, now, 1, 1)

        for kind in KINDS:

            if kind == "telemetry_stale":
                continue

            required = (
                1 if kind == "equipment_stopped"
                else self.config.confirm_samples
            )

            fired, previous = advance(
                state,
                kind,
                qualifying[kind],
                now,
                required,
                self.config.clear_samples
            )

            if fired:
                alerts.append(
                    self._raise(
                        telemetry.asset_id,
                        telemetry,
                        result,
                        kind,
                        now,
                        previous
                    )
                )

        state["last_status"] = result["status"]
        state["last_pump_status"] = telemetry.pump_status

        self.store.save_state(asset, state)

        return alerts

    def check_stale(self, now=None):

        now = now or datetime.now(timezone.utc)
        alerts = []

        for asset, seen_at in list(self.seen.items()):

            gap = (now - seen_at).total_seconds()

            if gap <= self.config.stale_s:
                continue

            state = self.store.load_state(asset) or new_state()

            if state.get("last_pump_status") != "running":
                continue

            fired, previous = advance(
                state,
                "telemetry_stale",
                True,
                now,
                1,
                self.config.clear_samples
            )

            if fired:
                alerts.append(
                    self._raise(
                        asset,
                        None,
                        None,
                        "telemetry_stale",
                        now,
                        previous,
                        gap=round(gap)
                    )
                )

            self.store.save_state(asset, state)

        return alerts

    def qualify(self, telemetry, result, state):

        qualifying = {kind: False for kind in KINDS}

        if telemetry.sensor_status != "ok":

            qualifying["sensor_fault"] = True

            return qualifying

        if (
            state.get("last_pump_status") == "running"
            and telemetry.pump_status == "off"
        ):

            qualifying["equipment_stopped"] = True

        status = result["status"]
        deficit = result.get("deficit_pct")
        actual = result.get("actual_flow_lpm")
        expected = result.get("expected_flow_lpm")

        if status == "maintenance":

            collapsed = (
                actual is not None
                and expected
                and actual <= expected * 0.05
            )

            if (
                deficit is not None
                and deficit >= self.config.failure_deficit_pct
            ) or collapsed:

                qualifying["equipment_failed"] = True

            else:

                qualifying["equipment_degraded"] = True

        return qualifying

    def _raise(
        self,
        asset,
        telemetry,
        result,
        kind,
        now,
        previous_fire,
        gap=None
    ):

        result = result or {}

        suppressed = False

        if previous_fire:

            age = (
                now - datetime.fromisoformat(previous_fire)
            ).total_seconds()

            suppressed = age < self.config.cooldown_s

        alert = {
            "id": "al_" + uuid4().hex[:12],
            "asset_id": asset,
            "kind": kind,
            "severity": SEVERITY[kind],
            "status": result.get("status", "unknown"),
            "deficit_pct": result.get("deficit_pct"),
            "expected_flow_lpm": result.get("expected_flow_lpm"),
            "actual_flow_lpm": result.get("actual_flow_lpm"),
            "message": message_for(
                asset, kind, result, gap
            ),
            "source": (
                telemetry.source
                if telemetry is not None
                else "synthetic"
            ),
            "raised_at": now.isoformat(),
            "email_state": (
                "suppressed" if suppressed else "queued"
            ),
            "email_to": None
        }

        stored = self.store.insert_alert(alert)

        if not suppressed:

            self.mailer.enqueue(stored)

        return self.store.get_alert(alert["id"])


def new_state():

    return {
        "last_status": "unknown",
        "last_pump_status": "unknown",
        "last_seen": None,
        "kinds": {}
    }


def advance(state, kind, qualifying, now, required, clear_required):
    """Move one kind's machine forward.

    Returns (fired, previous_fire) so the caller can decide the email
    cooldown against the fire that came before this one.
    """

    entry = state.setdefault("kinds", {}).setdefault(
        kind,
        {
            "state": "normal",
            "confirm": 0,
            "clear": 0,
            "last_fired": None
        }
    )

    if entry["state"] in ("normal", "pending"):

        if not qualifying:

            entry["confirm"] = 0
            entry["state"] = "normal"

            return False, None

        entry["confirm"] += 1

        if entry["confirm"] < required:

            entry["state"] = "pending"

            return False, None

        previous = entry["last_fired"]

        entry["state"] = "firing"
        entry["clear"] = 0
        entry["last_fired"] = now.isoformat()

        return True, previous

    if qualifying:

        entry["clear"] = 0

        return False, None

    entry["clear"] += 1

    if entry["clear"] >= clear_required:

        entry["state"] = "normal"
        entry["confirm"] = 0
        entry["clear"] = 0

    return False, None


def message_for(asset, kind, result, gap=None):

    deficit = result.get("deficit_pct")
    actual = result.get("actual_flow_lpm")
    expected = result.get("expected_flow_lpm")

    if kind == "equipment_degraded":

        return (
            f"{asset} discharge {actual} lpm against "
            f"{expected} lpm predicted healthy flow, "
            f"{deficit}% below. Sustained across "
            f"consecutive samples."
        )

    if kind == "equipment_failed":

        return (
            f"{asset} discharge collapsed to {actual} lpm "
            f"against {expected} lpm predicted, a "
            f"{deficit}% deficit. Treat as a failed pump."
        )

    if kind == "equipment_stopped":

        return (
            f"{asset} reported a running pump on the "
            f"previous sample and off on this one."
        )

    if kind == "sensor_fault":

        return (
            f"{asset} sensor is not reporting a usable "
            f"reading. Equipment condition cannot be judged."
        )

    return (
        f"No telemetry from {asset} for {gap} s while the "
        f"pump was running."
    )

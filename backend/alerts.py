import os

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from backend.store import Store
from backend.flow_profile import FLOW_PROFILE, EXPECTED_ENERGY_WH_PER_L


FLOW_KINDS = ("flow_minor", "flow_major", "flow_critical")


KINDS = (
    "equipment_degraded",
    "equipment_failed",
    "equipment_stopped",
    "sensor_fault",
    "telemetry_stale",
    "energy_anomaly"
) + FLOW_KINDS

SEVERITY = {
    "equipment_degraded": "warning",
    "equipment_failed": "critical",
    "equipment_stopped": "critical",
    "sensor_fault": "warning",
    "telemetry_stale": "warning",
    "energy_anomaly": "warning",
    "flow_minor": "minor",
    "flow_major": "major",
    "flow_critical": "critical",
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

    def __init__(self, store: Store, mailer, config=None, advisor=None):

        self.store = store
        self.mailer = mailer
        self.config = config or PolicyConfig()
        self.advisor = advisor
        self.seen = {}
        self.seeded = False

    def observe(self, telemetry, result, now=None):

        now = now or datetime.now(timezone.utc)

        asset = telemetry.asset_id

        state = self.store.load_state(asset) or new_state()

        state["last_seen"] = now.isoformat()
        self.seen[asset] = now

        alerts = []

        if (
            state.get("kinds", {})
            .get("telemetry_stale", {})
            .get("state") == "firing"
        ):
            advance(state, "telemetry_stale", "normal", now, 1, 1)

        if telemetry.simulation_profile == FLOW_PROFILE:
            return self._observe_flow(telemetry, result, state, now)

        signal = self.qualify(telemetry, result, state)

        for kind in KINDS:

            if kind == "telemetry_stale" or kind in FLOW_KINDS:
                continue

            required = (
                2 if kind == "equipment_stopped"
                else self.config.confirm_samples
            )

            fired, previous = advance(
                state,
                kind,
                signal[kind],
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
        state["ever_running"] = (
            state.get("ever_running", False)
            or telemetry.pump_status == "running"
        )

        self.store.save_state(asset, state)

        return alerts

    def _observe_flow(self, telemetry, result, state, now):
        previous_timestamp = state.get("flow_profile_timestamp")
        if (
            previous_timestamp
            and telemetry.timestamp < datetime.fromisoformat(previous_timestamp)
        ) or telemetry.message_id == state.get("flow_profile_message_id"):
            return []

        state["flow_profile_timestamp"] = telemetry.timestamp.isoformat()
        state["flow_profile_message_id"] = telemetry.message_id
        state["last_status"] = result["status"]
        state["last_pump_status"] = telemetry.pump_status
        state["ever_running"] = state.get("ever_running", False) or telemetry.pump_status == "running"
        stage = result["status"]
        alerts = []
        fresh = (now - telemetry.timestamp).total_seconds() <= self.config.stale_s

        if fresh and stage in ("healthy", "minor", "major", "critical"):
            if stage != state.get("flow_profile_stage"):
                state["flow_profile_stage"] = stage
                if stage != "healthy":
                    alerts.append(self._raise(
                        telemetry.asset_id, telemetry, result, "flow_" + stage, now, None
                    ))

        self.store.save_state(telemetry.asset_id, state)
        return alerts

    def check_stale(self, now=None):

        now = now or datetime.now(timezone.utc)

        if not self.seeded:

            for asset, data in self.store.states():

                if (
                    data.get("last_pump_status") == "running"
                    and data.get("last_seen")
                ):
                    self.seen.setdefault(
                        asset,
                        datetime.fromisoformat(data["last_seen"])
                    )

            self.seeded = True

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
                "qualify",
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

        signal = {kind: "normal" for kind in KINDS}

        if telemetry.sensor_status != "ok":

            if telemetry.pump_status == "running":
                signal["sensor_fault"] = "qualify"

            return signal

        if telemetry.pump_status == "off":

            signal["equipment_stopped"] = (
                "qualify"
                if state.get("ever_running")
                else "abnormal"
            )

        kind, level = self.equipment_level(result)

        if kind:
            signal[kind] = level

        excess = result.get("power_excess_pct")

        if kind is None and excess is not None:

            signal["energy_anomaly"] = (
                "qualify" if excess >= 25
                else "abnormal" if excess >= 10
                else "normal"
            )

        return signal

    def equipment_level(self, result):

        status = result["status"]

        if status not in ("maintenance", "watch"):
            return None, "normal"

        deficit = result.get("deficit_pct")
        actual = result.get("actual_flow_lpm")
        expected = result.get("expected_flow_lpm")

        collapsed = (
            actual is not None
            and expected
            and actual <= expected * 0.05
        )

        failed = (
            deficit is not None
            and deficit >= self.config.failure_deficit_pct
        ) or collapsed

        kind = (
            "equipment_failed" if failed
            else "equipment_degraded"
        )

        level = (
            "qualify" if status == "maintenance"
            else "abnormal"
        )

        return kind, level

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

        if self.advisor:

            try:
                self.advisor.enqueue(stored)
            except Exception:
                pass

        return self.store.get_alert(alert["id"])


def new_state():

    return {
        "last_status": "unknown",
        "last_pump_status": "unknown",
        "ever_running": False,
        "last_seen": None,
        "kinds": {}
    }


def advance(state, kind, signal, now, required, clear_required):
    """Move one kind's machine forward.

    signal is qualify, abnormal or normal. An abnormal sample neither
    confirms nor clears, so a wobble cannot shorten a clear run.
    Returns (fired, previous_fire).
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

        if signal != "qualify":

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

    if signal != "normal":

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

    if kind in FLOW_KINDS:
        intensity = result.get("energy_wh_per_l")
        actual_intensity = "unavailable" if intensity is None else f"{intensity} Wh/L"
        action = (
            "Immediate repair required."
            if kind == "flow_critical"
            else "Prioritize inspection and repair."
            if kind == "flow_major"
            else "Inspect pump and discharge path."
        )
        return (
            f"Synthetic {FLOW_PROFILE} demo: {asset} {SEVERITY[kind]} flow stage. "
            f"Discharge {actual} L/min; fixed expected flow {expected} L/min. "
            f"Expected intensity {EXPECTED_ENERGY_WH_PER_L} Wh/L; actual intensity {actual_intensity}. "
            f"Severity is based only on discharge flow. {action} "
            "Advisory simulation only; no real pump control."
        )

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

    if kind == "energy_anomaly":

        expected_power = result.get("expected_power_kw")
        excess = result.get("power_excess_pct")

        actual_power = expected_power * (1 + excess / 100)

        return (
            f"{asset} draws {actual_power:.2f} kW against "
            f"{expected_power:.2f} kW predicted for this "
            f"operating point, a {excess:.0f}% excess at "
            f"healthy flow."
        )

    return (
        f"No telemetry from {asset} for {gap} s while the "
        f"pump was running."
    )

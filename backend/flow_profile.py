FLOW_PROFILE = "flow-demo-v1"
EXPECTED_FLOW_LPM = 100.0
EXPECTED_ENERGY_WH_PER_L = 0.033

STATUS_PRIORITY = {
    "critical": 0,
    "major": 1,
    "minor": 2,
    "maintenance": 3,
    "watch": 4,
    "capacity_exceeded": 5,
    "unknown": 6,
    "healthy": 7,
    "standby": 8,
    "off": 9,
}


def classify_flow(flow):
    if flow >= 80:
        return "healthy"
    if flow >= 60:
        return "minor"
    if flow >= 40:
        return "major"
    return "critical"


def evaluate_flow(t):
    actual = t.discharge_lpm

    if t.source == "bench":
        deficit = None
        intensity = None
        if actual is not None:
            deficit = round(max(0, (EXPECTED_FLOW_LPM - actual) / EXPECTED_FLOW_LPM * 100), 2)
            if t.power_kw is not None and actual > 0:
                intensity = round(t.power_kw * 1000 / (60 * actual), 6)
        return {
            "asset_id": t.asset_id,
            "expected_flow_lpm": EXPECTED_FLOW_LPM,
            "actual_flow_lpm": actual,
            "deficit_pct": deficit,
            "energy_wh_per_l": intensity,
            "expected_energy_wh_per_l": None,
            "expected_power_kw": None,
            "power_excess_pct": None,
            "consecutive_deficit_samples": 0,
            "status": classify_flow(actual) if actual is not None else "unknown",
            "recommendation": "Bench rig reading; advisory, no plant control.",
            "model_version": "bench-rig-v1",
            "simulation_profile": t.simulation_profile,
            "pump_status": t.pump_status,
            "support_for": t.support_for,
            "source": t.source,
            "timestamp": t.timestamp.isoformat(),
        }

    expected = None
    intensity = None
    deficit = None

    if t.sensor_status != "ok":
        status = "unknown"
        action = "Verify sensor readings before diagnosing equipment."
    elif t.pump_status != "running":
        status = t.pump_status
        action = "Verify readiness. Performance has not been assessed."
    elif any(value is None for value in (
        t.water_level_m, t.speed_pct, t.static_head_m, actual
    )):
        status = "unknown"
        action = "Required sensor input missing. Verify readings."
    else:
        expected = EXPECTED_FLOW_LPM
        deficit = round(max(0, (expected - actual) / expected * 100), 2)
        if t.power_kw is not None and actual > 0:
            intensity = round(t.power_kw * 1000 / (60 * actual), 6)
        status = classify_flow(actual)
        action = {
            "healthy": "Continue routine monitoring.",
            "minor": "Minor flow reduction. Inspect pump and discharge path.",
            "major": "Major flow reduction. Prioritize inspection and repair.",
            "critical": "Immediate repair required. Seek immediate operator attention; inspect pump and discharge path.",
        }[status]

    return {
        "asset_id": t.asset_id,
        "expected_flow_lpm": expected,
        "actual_flow_lpm": actual,
        "deficit_pct": deficit,
        "energy_wh_per_l": intensity,
        "expected_energy_wh_per_l": EXPECTED_ENERGY_WH_PER_L,
        "expected_power_kw": (
            EXPECTED_ENERGY_WH_PER_L * 60 * expected / 1000
            if expected is not None else None
        ),
        "power_excess_pct": None,
        "consecutive_deficit_samples": 0,
        "status": status,
        "recommendation": action + " Synthetic flow demo only; advisory, no real pump control.",
        "model_version": FLOW_PROFILE,
        "simulation_profile": t.simulation_profile,
        "pump_status": t.pump_status,
        "support_for": t.support_for,
        "source": t.source,
        "timestamp": t.timestamp.isoformat(),
    }

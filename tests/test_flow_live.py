import math
import random
import sys
from datetime import datetime

import pytest

from iot_simulator import live
from iot_simulator.generate import current_from_power


PUMPS = ("PUMP-01", "PUMP-02", "PUMP-03")


def collect(*, ticks=100, seed=7, interval=5.0, stage_seconds=60.0, onset=None):
    samples = []
    result = live.run(
        profile="flow-demo",
        stage_seconds=stage_seconds,
        interval=interval,
        seed=seed,
        ticks=ticks,
        onset=onset,
        sleep=lambda _seconds: None,
        post_fn=samples.append,
    )
    assert result == ticks
    return samples


def without_envelope(samples):
    return [
        {key: value for key, value in sample.items()
         if key not in ("message_id", "timestamp")}
        for sample in samples
    ]


def primary(samples):
    return [sample for sample in samples if sample["asset_id"] == "PUMP-01"]


def intensity(sample):
    return sample["power_kw"] * 1000 / (60 * sample["discharge_lpm"])


def test_one_row_per_asset_per_tick_with_shared_timestamp():
    samples = collect(ticks=100)
    assert len(samples) == 300
    assert len({sample["message_id"] for sample in samples}) == len(samples)
    for offset in range(0, len(samples), 3):
        rows = samples[offset:offset + 3]
        assert tuple(row["asset_id"] for row in rows) == PUMPS
        assert len({row["timestamp"] for row in rows}) == 1
        assert datetime.fromisoformat(rows[0]["timestamp"]).utcoffset().total_seconds() == 0
        for row in rows:
            assert row["source"] == "synthetic"
            assert row["simulation_profile"] == "flow-demo-v1"
            assert row["sensor_status"] == "ok"
            assert row["water_level_m"] == 1.0
            assert row["static_head_m"] == 3.0
            assert row["inflow_lpm"] == (55.0 if row["pump_status"] == "running" else 0.0)
            assert "status" not in row


@pytest.mark.parametrize("seed", [0, 7, 91])
@pytest.mark.parametrize("interval,stage_seconds", [(5.0, 60.0), (0.5, 60.0)])
def test_literal_phase_ranges_anchors_and_monotonic_cycles(seed, interval, stage_seconds):
    stage_ticks = math.ceil(stage_seconds / interval)
    cycle_ticks = 4 * stage_ticks
    samples = primary(collect(
        seed=seed, interval=interval, stage_seconds=stage_seconds,
        ticks=cycle_ticks * 2,
    ))
    anchors = ((100.0, 80.5), (79.5, 60.0), (59.5, 40.0), (39.5, 20.0))
    energy_ranges = ((0.030, 0.033), (0.027, 0.033), (0.023, 0.027), (0.012, 0.0219))
    for cycle in range(2):
        rows = samples[cycle * cycle_ticks:(cycle + 1) * cycle_ticks]
        flows = [row["discharge_lpm"] for row in rows]
        assert all(a >= b for a, b in zip(flows, flows[1:]))
        for stage, (start, end) in enumerate(anchors):
            phase = rows[stage * stage_ticks:(stage + 1) * stage_ticks]
            assert phase[0]["discharge_lpm"] == start
            assert phase[-1]["discharge_lpm"] == end
            energy_min, energy_max = energy_ranges[stage]
            for stage_tick, row in enumerate(phase):
                flow = row["discharge_lpm"]
                ideal_flow = start + (end - start) * stage_tick / (stage_ticks - 1)
                assert abs(flow - ideal_flow) <= 0.2505
                assert end <= flow <= start
                if stage == 0:
                    assert 80.0 <= flow <= 100.0
                elif stage == 1:
                    assert 60.0 <= flow < 80.0
                elif stage == 2:
                    assert 40.0 <= flow < 60.0
                else:
                    assert 20.0 <= flow < 40.0
                assert row["pump_status"] == "running"
                assert energy_min - 1e-8 <= intensity(row) <= energy_max + 1e-8
    assert samples[cycle_ticks - 1]["discharge_lpm"] == 20.0
    assert samples[cycle_ticks]["discharge_lpm"] == 100.0


@pytest.mark.parametrize("interval,stage_seconds,stage_ticks", [
    (5.0, 60.0, 12),
    (5.0, 61.0, 13),
    (5.0, 6.0, 2),
    (5.0, 1.0, 1),
    (5.0, 0.25, 1),
    (60.0, 60.0, 1),
    (120.0, 60.0, 1),
])
def test_stage_tick_ceiling_and_same_tick_support_start_and_reset(
    interval, stage_seconds, stage_ticks
):
    cycle_ticks = 4 * stage_ticks
    samples = collect(
        interval=interval, stage_seconds=stage_seconds, ticks=cycle_ticks * 2 + 1,
    )
    for tick, offset in enumerate(range(0, len(samples), 3)):
        p1, p2, p3 = samples[offset:offset + 3]
        stage = (tick % cycle_ticks) // stage_ticks
        flow = p1["discharge_lpm"]
        assert (flow >= 80, 60 <= flow < 80, 40 <= flow < 60, flow < 40)[stage]
        assert 80 <= p2["discharge_lpm"] <= 100
        assert p2["pump_status"] == "running"
        assert 0.030 - 1e-8 <= intensity(p2) <= 0.033 + 1e-8
        assert p2["inflow_lpm"] == 55.0
        assert "support_for" not in p1
        assert "support_for" not in p2
        if stage == 3:
            assert p3["pump_status"] == "running"
            assert p3["support_for"] == "PUMP-01"
            assert 80 <= p3["discharge_lpm"] <= 100
            assert p3["speed_pct"] == 100.0
            assert 0.030 - 1e-8 <= intensity(p3) <= 0.033 + 1e-8
        else:
            assert p3["pump_status"] == "standby"
            assert "support_for" not in p3
            for field in ("speed_pct", "discharge_lpm", "power_kw", "current_a", "inflow_lpm"):
                assert p3[field] == 0.0


def test_seed_is_deterministic_and_onset_does_not_shorten_flow_stages():
    expected = without_envelope(collect(ticks=100))
    assert expected == without_envelope(collect(ticks=100))
    assert expected != without_envelope(collect(ticks=100, seed=8))
    assert expected == without_envelope(collect(ticks=100, onset=0.01))
    healthy_rows = primary(collect(ticks=12))
    assert len({round(intensity(row), 8) for row in healthy_rows}) > 1


class MidpointRandom(random.Random):
    def uniform(self, lower, upper):
        return (lower + upper) / 2


def test_power_is_derived_from_actual_wh_per_l_and_current_is_electrical_amps():
    fleet = live.FlowFleet(interval=5.0, stage_seconds=10.0)
    rng = MidpointRandom(7)
    for tick in range(8):
        rows = fleet.sample(rng)
        for row in rows:
            if row["pump_status"] != "running":
                continue
            expected_intensity = (0.0315, 0.030, 0.025, 0.01695)[tick // 2] if row["asset_id"] == "PUMP-01" else 0.0315
            power = expected_intensity * 60 * row["discharge_lpm"] / 1000
            assert row["power_kw"] == pytest.approx(power, abs=5e-10)
            assert intensity(row) == pytest.approx(expected_intensity, abs=1e-8)
            assert row["current_a"] == round(current_from_power(row["power_kw"]), 6)
            assert row["current_a"] not in (100.0, 0.033)
            assert not math.isclose(row["current_a"], expected_intensity)


@pytest.mark.parametrize("name", ["interval", "stage_seconds"])
@pytest.mark.parametrize("value", [0.0, -1.0, float("nan"), float("inf"), float("-inf")])
def test_invalid_timing_rejected_before_post(name, value):
    samples = []
    kwargs = {name: value}
    with pytest.raises(ValueError, match=name):
        live.run(profile="flow-demo", ticks=1, post_fn=samples.append, **kwargs)
    assert samples == []


def test_unknown_profile_rejected_before_post():
    samples = []
    with pytest.raises(ValueError, match="profile"):
        live.run(profile="unknown", ticks=1, post_fn=samples.append)
    assert samples == []


def test_library_default_is_still_legacy():
    implicit = []
    explicit = []
    for kwargs, samples in (({}, implicit), ({"profile": "legacy"}, explicit)):
        live.run(
            seed=7, ticks=80, sleep=lambda _seconds: None,
            post_fn=samples.append, **kwargs,
        )
    assert without_envelope(implicit) == without_envelope(explicit)
    assert all("simulation_profile" not in row for row in implicit)
    assert any(row["sensor_status"] == "missing" for row in implicit)


@pytest.mark.parametrize("argv,profile,stage_seconds,onset", [
    (["--ticks", "0"], "flow-demo", 60.0, None),
    (["--ticks", "0", "--onset", "1"], "flow-demo", 60.0, 1.0),
    (["--profile", "flow-demo", "--stage-seconds", "7"], "flow-demo", 7.0, None),
    (["--profile", "legacy", "--onset", "1"], "legacy", 60.0, 1.0),
])
def test_cli_profile_and_stage_defaults(monkeypatch, argv, profile, stage_seconds, onset):
    seen = {}
    monkeypatch.setattr(sys, "argv", ["iot_simulator.live", *argv])
    monkeypatch.setattr(live, "load_env", lambda: None)
    monkeypatch.setattr(live, "run", lambda **kwargs: seen.update(kwargs))
    assert live.main() == 0
    assert seen["profile"] == profile
    assert seen["stage_seconds"] == stage_seconds
    assert seen["onset"] == onset


def test_cli_rejects_unknown_profile(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["iot_simulator.live", "--profile", "unknown"])
    monkeypatch.setattr(live, "load_env", lambda: None)
    with pytest.raises(SystemExit) as error:
        live.main()
    assert error.value.code == 2


def test_post_failure_does_not_delay_backup_or_fleet_reset():
    samples = []

    def send(payload):
        if payload["asset_id"] == "PUMP-01":
            raise OSError("test-only ingest failure")
        samples.append(payload)

    assert live.run(
        profile="flow-demo", stage_seconds=1, interval=5, ticks=5,
        post_fn=send, sleep=lambda _seconds: None,
    ) == 5
    backup = [row for row in samples if row["asset_id"] == "PUMP-03"]
    assert [row["pump_status"] for row in backup] == [
        "standby", "standby", "standby", "running", "standby"
    ]
    assert backup[3]["support_for"] == "PUMP-01"
    assert "support_for" not in backup[4]

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from backend.schemas import Telemetry
from iot_simulator.generate import healthy_flow
from iot_simulator.live import post, run


PUMPS = ("PUMP-01", "PUMP-02", "PUMP-03")


def collect(seed=7, ticks=160, interval=5.0, onset=None):

    samples: list[dict] = []

    run(
        interval=interval,
        seed=seed,
        ticks=ticks,
        onset=onset,
        sleep=lambda _seconds: None,
        post_fn=samples.append
    )

    return samples


def only(samples, asset_id):

    return [
        sample for sample in samples
        if sample["asset_id"] == asset_id
    ]


def deficit(sample):

    predicted = healthy_flow(
        sample["water_level_m"],
        sample["speed_pct"],
        sample["static_head_m"]
    )

    return 1.0 - sample["discharge_lpm"] / predicted


def without_envelope(samples):

    return [
        {
            key: value for key, value in sample.items()
            if key not in ("message_id", "timestamp")
        }
        for sample in samples
    ]


def longest_run(values, value):

    best = run = 0

    for item in values:
        run = run + 1 if item == value else 0
        best = max(best, run)

    return best


def test_one_sample_per_pump_per_tick():

    samples = collect(ticks=40)

    assert len(samples) == 120

    for asset_id in PUMPS:
        assert len(only(samples, asset_id)) == 40


def test_payloads_validate():

    samples = collect()

    for sample in samples:
        Telemetry(**sample)

    assert len({s["message_id"] for s in samples}) == len(samples)
    assert {s["source"] for s in samples} == {"synthetic"}


def test_values_stay_in_model_domain():

    for sample in collect():

        assert 0.5 <= sample["water_level_m"] <= 1.5
        assert 2.4 <= sample["static_head_m"] <= 3.6
        assert 50.0 <= sample["inflow_lpm"] <= 150.0

        if sample["pump_status"] == "running":
            assert 70 <= sample["speed_pct"] <= 100
        else:
            assert sample["speed_pct"] == 0.0
            assert sample["discharge_lpm"] == 0.0
            assert sample["power_kw"] == 0.0
            assert sample["current_a"] == 0.0


def test_pump01_wears_then_recovers():

    readings = [
        deficit(sample)
        for sample in only(collect(), "PUMP-01")
        if sample["discharge_lpm"] is not None
    ]

    peak = max(readings)

    assert peak > 0.20
    assert any(value < 0.05 for value in readings[readings.index(peak):])


def test_pump02_reports_a_sensor_outage():

    samples = only(collect(), "PUMP-02")

    assert longest_run(
        [sample["sensor_status"] for sample in samples], "missing"
    ) >= 3

    for sample in samples:
        if sample["sensor_status"] == "missing":
            assert sample["discharge_lpm"] is None


def test_pump03_stops():

    assert longest_run(
        [
            sample["pump_status"]
            for sample in only(collect(), "PUMP-03")
        ],
        "off"
    ) >= 2


def test_storm_window_raises_inflow():

    per_tick = only(collect(ticks=80), "PUMP-01")

    wet = [tick for tick, sample in enumerate(per_tick) if sample["inflow_lpm"] > 100]

    assert wet
    assert wet == list(range(wet[0], wet[0] + len(wet)))


def test_seed_is_deterministic():

    assert without_envelope(collect(ticks=80)) == without_envelope(
        collect(ticks=80)
    )

    assert without_envelope(collect(ticks=80)) != without_envelope(
        collect(ticks=80, seed=8)
    )


def first_wear_tick(onset):

    for tick, sample in enumerate(only(collect(ticks=40, onset=onset), "PUMP-01")):
        if deficit(sample) > 0.02:
            return tick

    raise AssertionError("no wear observed")


def test_onset_shortens_the_healthy_phase():

    assert first_wear_tick(1.0) < first_wear_tick(None)


def test_post_sends_ingest_key_and_json():

    seen = {}

    class Handler(BaseHTTPRequestHandler):

        def do_POST(self):

            length = int(self.headers["Content-Length"])
            seen["path"] = self.path
            seen["key"] = self.headers["X-Ingest-Key"]
            seen["body"] = json.loads(self.rfile.read(length))

            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.handle_request)
    thread.start()

    try:
        post(
            f"http://127.0.0.1:{server.server_port}",
            {"asset_id": "PUMP-01"},
            "secret"
        )
    finally:
        thread.join(timeout=5)
        server.server_close()

    assert seen["path"] == "/api/v1/telemetry"
    assert seen["key"] == "secret"
    assert seen["body"] == {"asset_id": "PUMP-01"}

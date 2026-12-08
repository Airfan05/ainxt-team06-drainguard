import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from backend.schemas import Telemetry
from iot_simulator.generate import healthy_flow
from iot_simulator.live import post, run


PUMPS = ("PUMP-01", "PUMP-02", "PUMP-03")


def collect(seed=7, ticks=40, interval=5.0):

    samples: list[dict] = []

    run(
        interval=interval,
        seed=seed,
        ticks=ticks,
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


def test_values_stay_in_domain():

    for sample in collect():

        assert 0.6 <= sample["water_level_m"] <= 1.4
        assert 2.2 <= sample["static_head_m"] <= 3.8
        assert 50 <= sample["inflow_lpm"] <= 60

        if sample["pump_status"] == "running":
            assert 70 <= sample["speed_pct"] <= 100
        else:
            assert sample["speed_pct"] == 0


def test_pump02_healthy_and_pump01_worn():

    samples = collect()

    for sample in only(samples, "PUMP-02"):
        if sample["discharge_lpm"] is not None:
            assert abs(deficit(sample)) < 0.05

    worn = [
        sample for sample in only(samples, "PUMP-01")
        if sample["discharge_lpm"] is not None
    ][-1]

    assert deficit(worn) > 0.20


def test_pump03_standby():

    for sample in only(collect(), "PUMP-03"):

        assert sample["pump_status"] == "standby"
        assert sample["discharge_lpm"] == 0.0
        assert sample["speed_pct"] == 0.0
        assert sample["water_level_m"] is not None
        assert sample["static_head_m"] is not None


def test_seed_is_deterministic():

    assert without_envelope(collect(seed=7)) == without_envelope(collect(seed=7))

    assert without_envelope(collect(seed=7)) != without_envelope(collect(seed=8))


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

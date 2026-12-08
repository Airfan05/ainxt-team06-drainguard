import time

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend.alerts import Monitor, PolicyConfig
from backend.llm import Advisor, Llm, clean, prompt_for
from backend.schemas import Telemetry
from backend.store import Store


NOW = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)


class Recording:
    def __init__(self, answer="Check the discharge path."):
        self.answer = answer
        self.asked = []

    configured = True

    def advise(self, alert):
        self.asked.append(alert["id"])
        return self.answer


def alert(advice=None):

    return {
        "id": "al_test000001",
        "asset_id": "PUMP-01",
        "kind": "equipment_degraded",
        "severity": "warning",
        "status": "maintenance",
        "deficit_pct": 27.4,
        "expected_flow_lpm": 96.1,
        "actual_flow_lpm": 69.8,
        "message": "PUMP-01 flow 27.4% below predicted.",
        "source": "synthetic",
        "raised_at": NOW.isoformat(),
        "email_state": "skipped",
        "email_to": None,
        "advice": advice
    }


def test_a_key_is_required():

    assert Llm("", "", "m").configured is False
    assert Llm("https://x/v1", "key", "m").configured is True


def test_advise_sends_the_alert_and_cleans_the_reply():

    seen = {}

    def handler(request):

        seen["url"] = str(request.url)
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = request.content.decode()

        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "  Inspect\n the seal.  "}}
                ]
            }
        )

    llm = Llm(
        "https://api.test/v1",
        "key",
        "deepseek-v4.1-flash-1017",
        transport=httpx.MockTransport(handler)
    )

    assert llm.advise(alert()) == "Inspect the seal."
    assert seen["url"] == "https://api.test/v1/chat/completions"
    assert seen["auth"] == "Bearer key"
    assert "PUMP-01" in seen["body"]
    assert "deepseek-v4.1-flash-1017" in seen["body"]


def test_a_failed_call_returns_nothing():

    llm = Llm(
        "https://api.test/v1",
        "key",
        "m",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(503)
        )
    )

    assert llm.advise(alert()) is None


def test_clean_caps_the_length():

    assert clean("a\n\nb") == "a b"
    assert len(clean("word " * 200)) <= 320


def test_clean_refuses_empty_replies_and_trims_to_two_sentences():

    assert clean(None) is None
    assert clean("") is None
    assert clean("One. Two. Three. Four.") == "One. Two."


def test_prompt_names_the_data_source():

    physical = alert()
    physical["source"] = "physical"

    assert "physical plant telemetry" in prompt_for(physical)
    assert "software simulation" in prompt_for(alert())


def test_a_broken_advisor_does_not_block_the_email(tmp_path):

    store = Store(str(tmp_path / "broken.db"))

    class Broken:
        configured = True

        def enqueue(self, alert):
            raise RuntimeError("queue is gone")

    sent = []

    class Mailer:
        def enqueue(self, alert):
            sent.append(alert["id"])

    monitor = Monitor(
        store,
        Mailer(),
        PolicyConfig(),
        Broken()
    )

    opinion = {
        "status": "maintenance",
        "deficit_pct": 27.0,
        "actual_flow_lpm": 73.0,
        "expected_flow_lpm": 100.0
    }

    raised = []

    for index in range(3):
        raised += monitor.observe(
            telemetry(),
            opinion,
            NOW + timedelta(seconds=5 * index)
        )

    assert len(raised) == 1
    assert sent == [raised[0]["id"]]

    store.close()


def test_prompt_states_the_facts_and_the_caveat():

    text = prompt_for(alert())

    assert "PUMP-01" in text
    assert "96.1" in text
    assert "27.4" in text
    assert "software simulation" in text


def test_advisor_stores_the_note(tmp_path):

    store = Store(str(tmp_path / "advice.db"))
    store.insert_alert(alert())

    advisor = Advisor(store, Recording())
    advisor.enqueue(store.get_alert("al_test000001"))

    deadline = time.time() + 3

    while time.time() < deadline:
        if store.get_alert("al_test000001")["advice"]:
            break
        time.sleep(0.02)

    assert store.get_alert("al_test000001")["advice"] == (
        "Check the discharge path."
    )

    store.close()


def test_a_silent_model_leaves_the_alert_untouched(tmp_path):

    store = Store(str(tmp_path / "silent.db"))
    store.insert_alert(alert())

    advisor = Advisor(store, Recording(answer=None))
    advisor.enqueue(store.get_alert("al_test000001"))

    time.sleep(0.2)

    assert store.get_alert("al_test000001")["advice"] is None
    assert store.get_alert("al_test000001")["message"].startswith("PUMP-01")

    store.close()


class Queued:
    def __init__(self, store):
        self.store = store
        self.ids = []
        self.existed = []

    def enqueue(self, alert):
        self.ids.append(alert["id"])
        self.existed.append(
            self.store.get_alert(alert["id"]) is not None
        )


def telemetry():

    return Telemetry(
        message_id="m-1",
        asset_id="PUMP-01",
        timestamp=NOW,
        source="synthetic",
        pump_status="running",
        sensor_status="ok",
        water_level_m=1.0,
        speed_pct=100.0,
        static_head_m=3.0,
        discharge_lpm=73.0,
        inflow_lpm=55.0,
        power_kw=1.5,
        current_a=3.0
    )


OPINION = {
    "status": "maintenance",
    "deficit_pct": 27.0,
    "actual_flow_lpm": 73.0,
    "expected_flow_lpm": 100.0
}


def test_the_monitor_asks_only_after_the_alert_exists(tmp_path):

    store = Store(str(tmp_path / "monitor.db"))
    advisor = Queued(store)

    class Mailer:
        def enqueue(self, alert):
            pass

    monitor = Monitor(
        store,
        Mailer(),
        PolicyConfig(),
        advisor
    )

    raised = []

    for index in range(3):
        raised += monitor.observe(
            telemetry(),
            OPINION,
            NOW + timedelta(seconds=5 * index)
        )

    assert len(raised) == 1
    assert advisor.ids == [raised[0]["id"]]
    assert advisor.existed == [True]
    assert store.list_alerts()[0]["advice"] is None

    store.close()

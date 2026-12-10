"""The flood narrative may explain, never invent a number."""

from backend.flood_agent import explain, numbers_in


COMPUTED = {
    "inflow_lpm": 216.7,
    "outflow_lpm": 100.0,
    "net_lpm": 116.7,
    "fill_min": 257.1,
    "fill_min_low": 180.0,
    "fill_min_high": 340.0,
    "band": "watch",
    "rain_mm_3h": 30.0,
    "healthy_pumps": 1
}


class Model:

    configured = True

    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    def complete(self, system, messages, max_tokens=500):
        self.calls += 1
        return self.reply


class Off:
    configured = False


def test_a_grounded_sentence_is_accepted():

    model = Model(
        "Inflow is 216.7 L/min against 100 L/min of pumping. "
        "The sump overflows in 257.1 min. Band watch."
    )

    text = explain(model, COMPUTED, {"rain_mm_3h": 30.0})

    assert text is not None
    assert "216.7" in text
    assert model.calls == 1


def test_an_invented_number_is_refused():

    model = Model(
        "Inflow is 216.7 L/min and the sump overflows in 42 min."
    )

    assert explain(model, COMPUTED, {}) is None


def test_more_than_three_sentences_is_refused():

    model = Model(
        "Inflow is 216.7 L/min. Pumping is 100 L/min. Overflows in 257.1 min. "
        "Band watch."
    )

    assert explain(model, COMPUTED, {}) is None


def test_no_model_configured_returns_nothing():

    assert explain(Off(), COMPUTED, {}) is None


def test_a_provider_error_is_not_an_outage():

    class Broken:
        configured = True

        def complete(self, *args, **kwargs):
            raise OSError("provider down")

    assert explain(Broken(), COMPUTED, {}) is None


def test_numbers_in_reads_nested_structures():

    found = numbers_in({"a": 1.5, "b": ["2", {"c": 3}], "d": True})

    assert "1.5" in found
    assert "2" in found
    assert "3" in found
    assert "True" not in found

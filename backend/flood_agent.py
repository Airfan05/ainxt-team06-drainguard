"""Optional model narrative for the flood forecast.

The model may explain the balance. It may not add a number: every figure in its
reply must already be in the computed balance, or the reply is thrown away and
the deterministic sentence is used instead.
"""

import re


SYSTEM = (
    "You explain a computed drainage water balance to an operator. "
    "Use only the numbers in the payload. Never invent, round or estimate a "
    "number. Never give a command to a pump. "
    "Write at most three plain sentences, no markdown, no lists, no links."
)

NUMBER = re.compile(r"\d+(?:\.\d+)?")
# A decimal point is not a sentence end.
SENTENCE = re.compile(r"[.!?](?=\s|$)")


def numbers_in(value, found=None):

    if found is None:
        found = set()

    if isinstance(value, bool):
        return found

    if isinstance(value, (int, float)):
        found.add(f"{value:g}")
        found.add(f"{float(value):.1f}")
        return found

    if isinstance(value, str):
        for match in NUMBER.findall(value):
            found.add(match)
            try:
                found.add(f"{float(match):g}")
                found.add(f"{float(match):.1f}")
            except ValueError:
                pass
        return found

    if isinstance(value, dict):
        for item in value.values():
            numbers_in(item, found)
        return found

    if isinstance(value, (list, tuple)):
        for item in value:
            numbers_in(item, found)

    return found


def explain(llm, computed, rain, max_sentences=3):

    if not getattr(llm, "configured", False):
        return None

    allowed = numbers_in(computed) | numbers_in(rain or {})

    payload = {
        "inflow_lpm": computed.get("inflow_lpm"),
        "outflow_lpm": computed.get("outflow_lpm"),
        "net_lpm": computed.get("net_lpm"),
        "fill_min": computed.get("fill_min"),
        "fill_min_low": computed.get("fill_min_low"),
        "fill_min_high": computed.get("fill_min_high"),
        "band": computed.get("band"),
        "rain_mm_3h": computed.get("rain_mm_3h"),
        "healthy_pumps": computed.get("healthy_pumps")
    }

    try:
        reply = llm.complete(
            SYSTEM,
            [
                {
                    "role": "user",
                    "content": (
                        "Explain this balance in three sentences or fewer:\n"
                        + repr(payload)
                    )
                }
            ],
            max_tokens=220
        )
    except Exception:  # noqa: BLE001 - a model failure is not an outage
        return None

    if not reply:
        return None

    text = " ".join(str(reply).split())

    if not text or len(text) > 600:
        return None

    if len(SENTENCE.findall(text)) > max_sentences:
        return None

    for number in NUMBER.findall(text):
        if number not in allowed and f"{float(number):g}" not in allowed:
            return None

    return text

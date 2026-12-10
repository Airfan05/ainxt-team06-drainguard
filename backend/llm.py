import os
import queue
import re
import threading

from dataclasses import dataclass

import httpx


SYSTEM = (
    "You are a maintenance assistant for drainage pumps. "
    "Answer in at most two sentences. "
    "Name what the reading suggests, then one concrete inspection step. "
    "Do not state a confirmed cause. Do not invent numbers. "
    "For flow-demo-v1 use the backend stage; current and energy intensity never determine severity. "
    "Critical flow alerts require immediate repair and operator attention, not a 24-hour window. "
    "Identify synthetic telemetry as simulation. Advisory only: never issue physical "
    "commands or claim to have operated a pump or activated backup support."
)


@dataclass(frozen=True)
class Llm:
    base_url: str
    api_key: str
    model: str
    timeout: float = 8.0
    transport: object = None

    @classmethod
    def from_env(cls):

        return cls(
            base_url=os.getenv(
                "DRAINGUARD_LLM_BASE_URL",
                "https://api.experientiallabs.ai/v1"
            ).rstrip("/"),
            api_key=os.getenv("DRAINGUARD_LLM_API_KEY", ""),
            model=os.getenv(
                "DRAINGUARD_LLM_MODEL",
                "deepseek-v4.1-flash-1017"
            ),
            timeout=_number(
                os.getenv("DRAINGUARD_LLM_TIMEOUT_S"),
                8.0
            )
        )

    @property
    def configured(self):

        return bool(
            self.api_key and self.base_url and self.model
        )

    def advise(self, alert):

        return self.complete(
            SYSTEM,
            [{"role": "user", "content": prompt_for(alert)}]
        )

    def complete(self, system, messages, max_tokens=400):

        if not self.configured:
            return None

        try:

            with httpx.Client(
                timeout=self.timeout,
                transport=self.transport
            ) as client:

                response = client.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}"
                    },
                    json={
                        "model": self.model,
                        "messages": [
                            {
                                "role": "system",
                                "content": system
                            },
                            *messages
                        ],
                        "max_tokens": max_tokens,
                        "temperature": 0.2
                    }
                )

                response.raise_for_status()

                text = response.json()[
                    "choices"
                ][0]["message"]["content"]

        except Exception:

            return None

        return clean(text)


class Advisor:
    """Asks the model for an operator note after the alert already exists."""

    def __init__(self, store, llm):

        self.store = store
        self.llm = llm
        self.queue = queue.Queue(maxsize=200)

        if llm.configured:
            threading.Thread(
                target=self._drain,
                name="drainguard-llm",
                daemon=True
            ).start()

    def enqueue(self, alert):

        if not self.llm.configured:
            return

        try:
            self.queue.put_nowait(alert)
        except queue.Full:
            # The note is optional; a backlog must never stall an alert.
            return

    def _drain(self):

        while True:

            alert = self.queue.get()

            advice = self.llm.advise(alert)

            if not advice:
                continue

            try:
                self.store.set_alert_advice(
                    alert["id"], advice
                )
            except Exception:
                continue


def prompt_for(alert):

    lines = [
        f"Asset: {alert['asset_id']}",
        f"Condition: {alert['kind'].replace('_', ' ')}",
        f"Severity: {alert['severity']}"
    ]

    if alert.get("expected_flow_lpm") is not None:
        lines.append(
            f"Predicted healthy flow: "
            f"{alert['expected_flow_lpm']} lpm"
        )

    if alert.get("actual_flow_lpm") is not None:
        lines.append(
            f"Measured flow: {alert['actual_flow_lpm']} lpm"
        )

    if alert.get("deficit_pct") is not None:
        lines.append(
            f"Flow deficit: {alert['deficit_pct']}%"
        )

    lines.append(f"Alert text: {alert['message']}")
    lines.append(
        "These values come from "
        + (
            "physical plant telemetry."
            if alert.get("source") == "physical"
            else "a software simulation."
        )
    )
    if alert.get("kind") == "flow_critical":
        lines.append("Immediate repair required. Recommend immediate operator attention.")
    lines.append(
        "Write an advisory operator note for this historical alert entry; "
        "do not claim it is the current state or issue real control commands."
    )

    return "\n".join(lines)


def _number(value, default):

    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def clean(text):

    if not text:
        return None

    value = " ".join(str(text).split())
    value = two_sentences(value)

    if len(value) > 320:
        value = value[:317].rstrip() + "..."

    return value or None


def two_sentences(value):

    parts = re.split(r"(?<=[.!?])\s+", value, maxsplit=2)

    if len(parts) > 2:
        return parts[0] + " " + parts[1]

    return value

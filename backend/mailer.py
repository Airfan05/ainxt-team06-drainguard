import os
import queue
import smtplib
import ssl
import threading

from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage

from backend.store import Store


KIND_LABELS = {
    "equipment_degraded": "equipment degraded",
    "equipment_failed": "equipment failure",
    "equipment_stopped": "pump stopped",
    "sensor_fault": "sensor fault",
    "energy_anomaly": "energy anomaly",
    "telemetry_stale": "telemetry stale"
}


@dataclass(frozen=True)
class Smtp:
    host: str
    port: int
    user: str
    password: str
    sender: str
    tls: str

    @classmethod
    def from_env(cls):

        host = os.getenv("DRAINGUARD_SMTP_HOST", "")
        user = os.getenv("DRAINGUARD_SMTP_USER", "")
        port = int(os.getenv("DRAINGUARD_SMTP_PORT", "587"))

        tls = os.getenv("DRAINGUARD_SMTP_TLS", "").lower()

        if not tls:
            tls = "ssl" if port == 465 else "starttls"

        return cls(
            host=host,
            port=port,
            user=user,
            password=os.getenv("DRAINGUARD_SMTP_PASSWORD", ""),
            sender=os.getenv("DRAINGUARD_SMTP_FROM", "") or user,
            tls=tls
        )

    @property
    def configured(self):
        return bool(self.host and self.sender)


class Mailer:

    def __init__(self, store: Store, smtp: Smtp | None = None):

        self.store = store
        self.smtp = smtp or Smtp.from_env()
        self.queue = queue.Queue()
        self.worker = threading.Thread(
            target=self._drain,
            name="drainguard-mail",
            daemon=True
        )
        self.worker.start()
        self.requeue_pending()

    def requeue_pending(self):
        """Pick up alerts a previous process left queued.

        shortcut: a send that succeeded just before a crash is retried
        once, so a duplicate mail is possible after a hard kill.
        """

        if not self.smtp.configured or not self.enabled():
            return

        for alert in self.store.queued_alerts():

            to = (alert["email"] or {}).get("to") or self.recipient()

            if not to:
                continue

            self.queue.put((alert["id"], to, alert))

    # Delivery

    def recipient(self):

        configured = self.store.get_setting("alert_email", "")

        return configured or os.getenv("DRAINGUARD_ALERT_TO", "")

    def enabled(self):

        return bool(
            self.store.get_setting("email_enabled", True)
        )

    def enqueue(self, alert):

        to = self.recipient()

        if not self.enabled():
            self.store.set_alert_email(
                alert["id"], "skipped", to, "email disabled"
            )
            return "skipped"

        if not to:
            self.store.set_alert_email(
                alert["id"], "skipped", None, "no recipient configured"
            )
            return "skipped"

        if not self.smtp.configured:
            self.store.set_alert_email(
                alert["id"], "skipped", to, "SMTP not configured"
            )
            return "skipped"

        self.store.set_alert_email(
            alert["id"], "queued", to, None
        )

        self.queue.put((alert["id"], to, alert))

        return "queued"

    def send_now(self, to, subject, body):

        if not self.smtp.configured:
            return "skipped", "SMTP not configured"

        try:
            self._deliver(to, subject, body)
        except Exception as error:
            return "failed", str(error)[:300]

        return "sent", None

    def _deliver(self, to, subject, body):

        message = EmailMessage()

        message["Subject"] = subject
        message["From"] = self.smtp.sender
        message["To"] = to
        message["Date"] = datetime.now(
            timezone.utc
        ).strftime("%a, %d %b %Y %H:%M:%S %z")

        message.set_content(body)

        context = ssl.create_default_context()

        if self.smtp.tls == "ssl":

            server = smtplib.SMTP_SSL(
                self.smtp.host,
                self.smtp.port,
                timeout=10,
                context=context
            )

        else:

            server = smtplib.SMTP(
                self.smtp.host,
                self.smtp.port,
                timeout=10
            )

        with server:

            if self.smtp.tls == "starttls":
                server.starttls(context=context)

            if self.smtp.user:
                server.login(
                    self.smtp.user,
                    self.smtp.password
                )

            server.send_message(message)

    def _drain(self):

        while True:

            alert_id, to, alert = self.queue.get()

            try:

                self._deliver(
                    to,
                    email_subject(alert),
                    email_body(alert)
                )

                state, error = "sent", None

            except Exception as exception:

                state, error = "failed", str(exception)[:300]

            try:

                self.store.set_alert_email(
                    alert_id, state, to, error
                )

            except Exception:

                # A database hiccup must not stop every later send.
                continue


def email_subject(alert):

    label = KIND_LABELS.get(alert["kind"], alert["kind"])
    severity = alert["severity"].upper()

    return (
        f"[DrainGuard {severity}] "
        f"{alert['asset_id']} {label}"
    )


def email_body(alert):

    lines = [
        f"Asset: {alert['asset_id']}",
        f"Condition: {KIND_LABELS.get(alert['kind'], alert['kind'])}",
        f"Severity: {alert['severity']}",
        f"Raised: {alert['raised_at']}",
        ""
    ]

    if alert.get("expected_flow_lpm") is not None:
        lines.append(
            f"Predicted healthy flow: {alert['expected_flow_lpm']} lpm"
        )

    if alert.get("actual_flow_lpm") is not None:
        lines.append(
            f"Measured flow: {alert['actual_flow_lpm']} lpm"
        )

    if alert.get("deficit_pct") is not None:
        lines.append(
            f"Flow deficit: {alert['deficit_pct']}%"
        )
        lines.append("")

    lines.append(alert["message"])
    lines.append("")
    lines.append(
        "Advisory only. Pump control and protective systems remain independent."
    )

    return "\n".join(lines)

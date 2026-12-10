import os
import queue
import smtplib
import ssl
import threading
import time

from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage

import httpx

from backend.store import Store


KIND_LABELS = {
    "equipment_degraded": "equipment degraded",
    "equipment_failed": "equipment failure",
    "equipment_stopped": "pump stopped",
    "sensor_fault": "sensor fault",
    "energy_anomaly": "energy anomaly",
    "telemetry_stale": "telemetry stale",
    "flow_minor": "minor flow reduction",
    "flow_major": "major flow reduction",
    "flow_critical": "critical flow reduction. Immediate repair required",
}


@dataclass(frozen=True)
class Smtp:
    host: str
    port: int
    user: str
    password: str
    sender: str
    tls: str
    auth: str = "password"
    client_id: str = ""
    client_secret: str = ""
    refresh_token: str = ""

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
            tls=tls,
            auth=os.getenv(
                "DRAINGUARD_SMTP_AUTH", "password"
            ).lower(),
            client_id=os.getenv("DRAINGUARD_OAUTH_CLIENT_ID", ""),
            client_secret=os.getenv(
                "DRAINGUARD_OAUTH_CLIENT_SECRET", ""
            ),
            refresh_token=os.getenv(
                "DRAINGUARD_OAUTH_REFRESH_TOKEN", ""
            )
        )

    @property
    def configured(self):

        if not (self.host and self.sender and self.user):
            return False

        if self.auth == "oauth2":

            return bool(
                self.client_id
                and self.client_secret
                and self.refresh_token
            )

        return bool(self.password)


def oauth_string(user, token):

    return f"user={user}\x01auth=Bearer {token}\x01\x01"


def describe(error):

    if isinstance(error, smtplib.SMTPAuthenticationError):
        return (
            "SMTP login was refused. Use an App Password, "
            "or set DRAINGUARD_SMTP_AUTH=oauth2."
        )

    if isinstance(error, smtplib.SMTPServerDisconnected):
        return (
            "The mail server closed the connection during login. "
            "Gmail does this when the password is not an App Password."
        )

    return str(error)[:300]


class Mailer:

    def __init__(self, store: Store, smtp: Smtp | None = None, transport=None):

        self.store = store
        self.smtp = smtp or Smtp.from_env()
        self.transport = transport
        self._token = None
        self._token_expiry = 0.0
        self._token_lock = threading.Lock()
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
            return "failed", describe(error)

        return "sent", None

    def _access_token(self):

        with self._token_lock:

            if self._token and time.time() < self._token_expiry - 60:
                return self._token

            url = os.getenv(
                "DRAINGUARD_OAUTH_TOKEN_URL",
                "https://oauth2.googleapis.com/token"
            )

            with httpx.Client(
                timeout=10,
                transport=self.transport
            ) as client:

                response = client.post(
                    url,
                    data={
                        "grant_type": "refresh_token",
                        "client_id": self.smtp.client_id,
                        "client_secret": self.smtp.client_secret,
                        "refresh_token": self.smtp.refresh_token
                    }
                )

                response.raise_for_status()

                body = response.json()

            self._token = body["access_token"]
            self._token_expiry = time.time() + int(
                body.get("expires_in", 3600)
            )

            return self._token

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

            if self.smtp.auth == "oauth2":

                token = self._access_token()

                server.auth(
                    "XOAUTH2",
                    lambda challenge=None: oauth_string(
                        self.smtp.user, token
                    ),
                    initial_response_ok=True
                )

            elif self.smtp.user:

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

                state, error = "failed", describe(exception)

            try:

                self.store.set_alert_email(
                    alert_id, state, to, error
                )

            except Exception:

                # A database hiccup must not stop every later send.
                pass
            finally:
                self.queue.task_done()


def email_subject(alert):

    label = KIND_LABELS.get(alert["kind"], alert["kind"])
    severity = alert["severity"].upper()

    provenance = " [Synthetic flow-demo-v1]" if alert["kind"].startswith("flow_") else ""
    return (
        f"[DrainGuard {severity}] "
        f"{alert['asset_id']} {label}{provenance}"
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
        label = "Fixed demo expected flow" if alert["kind"].startswith("flow_") else "Predicted healthy flow"
        lines.append(
            f"{label}: {alert['expected_flow_lpm']} lpm"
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

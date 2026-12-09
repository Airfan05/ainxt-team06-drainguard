import smtplib

import httpx
import pytest

from backend import mailer
from backend.mailer import Mailer, Smtp, oauth_string
from backend.store import Store


def oauth_smtp(**overrides):

    values = {
        "host": "smtp.gmail.com",
        "port": 587,
        "user": "ops@example.com",
        "password": "",
        "sender": "ops@example.com",
        "tls": "starttls",
        "auth": "oauth2",
        "client_id": "client",
        "client_secret": "secret",
        "refresh_token": "refresh"
    }

    values.update(overrides)

    return Smtp(**values)


def test_oauth_configuration_needs_no_password():

    assert oauth_smtp().configured is True
    assert oauth_smtp(refresh_token="").configured is False
    assert oauth_smtp(client_secret="").configured is False
    assert oauth_smtp(auth="password").configured is False


def test_password_configuration_needs_a_password():

    smtp = oauth_smtp(auth="password", password="")

    assert smtp.configured is False

    assert oauth_smtp(
        auth="password", password="secret"
    ).configured is True


def test_oauth_string_shape():

    assert oauth_string("a@b.c", "tok") == (
        "user=a@b.c\x01auth=Bearer tok\x01\x01"
    )


def test_the_access_token_is_cached_and_refreshed(tmp_path, monkeypatch):

    store = Store(str(tmp_path / "oauth.db"))
    calls = []

    def handler(request):

        calls.append(request.content.decode())

        return httpx.Response(
            200,
            json={
                "access_token": "tok-1",
                "expires_in": 3600
            }
        )

    client = Mailer(
        store,
        oauth_smtp(),
        transport=httpx.MockTransport(handler)
    )

    assert client._access_token() == "tok-1"
    assert client._access_token() == "tok-1"
    assert len(calls) == 1
    assert "grant_type=refresh_token" in calls[0]
    assert "refresh_token=refresh" in calls[0]

    store.close()


def test_smtp_uses_xoauth2_instead_of_login(tmp_path, monkeypatch):

    store = Store(str(tmp_path / "smtp.db"))

    class FakeServer:

        def __init__(self, *args, **kwargs):
            self.auth_calls = []
            self.login_calls = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            pass

        def auth(self, mechanism, authobject, initial_response_ok=True):
            self.auth_calls.append((mechanism, authobject()))

        def login(self, user, password):
            self.login_calls.append((user, password))

        def send_message(self, message):
            self.sent = message

    servers = []

    def factory(*args, **kwargs):
        server = FakeServer()
        servers.append(server)
        return server

    monkeypatch.setattr(mailer.smtplib, "SMTP", factory)

    client = Mailer(store, oauth_smtp())
    monkeypatch.setattr(client, "_access_token", lambda: "tok-2")

    client._deliver("to@example.com", "subject", "body")

    assert servers[0].auth_calls == [
        ("XOAUTH2", "user=ops@example.com\x01auth=Bearer tok-2\x01\x01")
    ]
    assert servers[0].login_calls == []
    assert servers[0].sent["To"] == "to@example.com"

    store.close()


def test_login_refusal_explains_itself():

    assert "App Password" in mailer.describe(
        smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
    )

    assert "oauth2" in mailer.describe(
        smtplib.SMTPAuthenticationError(535, b"nope")
    )

    assert mailer.describe(ValueError("boom")) == "boom"


def test_a_failed_token_refresh_surfaces_as_a_send_failure(tmp_path):
    store = Store(str(tmp_path / "bad.db"))

    client = Mailer(
        store,
        oauth_smtp(),
        transport=httpx.MockTransport(
            lambda request: httpx.Response(400, json={"error": "invalid_grant"})
        )
    )

    state, error = client.send_now(
        "to@example.com", "subject", "body"
    )

    assert state == "failed"
    assert error

    store.close()

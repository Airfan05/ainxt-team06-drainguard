from datetime import datetime, timedelta, timezone

import json
import smtplib
from collections import defaultdict

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ai_engine.model import evaluate
from backend.schemas import Telemetry
from backend.alerts import Monitor, PolicyConfig
from backend.store import Store
from backend import main
from backend.chat import Chat, build_context
from backend.flow_profile import classify_flow
from backend.llm import Llm
from backend.mailer import Mailer, Smtp


def sample(**overrides):
    payload = {
        "message_id": "flow-sample",
        "asset_id": "PUMP-01",
        "timestamp": datetime.now(timezone.utc),
        "source": "synthetic",
        "simulation_profile": "flow-demo-v1",
        "pump_status": "running",
        "sensor_status": "ok",
        "water_level_m": 1.0,
        "speed_pct": 100.0,
        "static_head_m": 3.0,
        "discharge_lpm": 100.0,
        "inflow_lpm": 150.0,
        "power_kw": 0.198,
        "current_a": 1.0,
    }
    payload.update(overrides)
    return Telemetry(**payload)


class NoModel:
    def predict(self, telemetry):
        raise AssertionError("Marked telemetry must not use the legacy model")

    predict_power = predict


@pytest.mark.parametrize("flow,status", [
    (100, "healthy"), (80, "healthy"), (80.001, "healthy"),
    (79.999, "minor"), (60, "minor"), (60.001, "minor"),
    (59.999, "major"), (40, "major"), (40.001, "major"),
    (39.999, "critical"), (0, "critical"),
])
def test_absolute_flow_boundaries(flow, status):
    result = evaluate([sample(discharge_lpm=flow)], NoModel())
    assert result["status"] == status
    assert classify_flow(flow) == status
    assert result["expected_flow_lpm"] == 100.0
    assert result["expected_energy_wh_per_l"] == 0.033
    assert result["simulation_profile"] == "flow-demo-v1"
    assert result["pump_status"] == "running"
    assert result["support_for"] is None


def test_marker_rejects_physical_telemetry():
    with pytest.raises(ValidationError):
        sample(source="physical")


class RecordingQueue:
    def __init__(self):
        self.calls = []

    def enqueue(self, alert):
        self.calls.append(alert)


@pytest.fixture
def rig(tmp_path):
    path = str(tmp_path / "flow.db")
    store = Store(path)
    mail = RecordingQueue()
    advice = RecordingQueue()
    monitor = Monitor(store, mail, PolicyConfig(cooldown_s=3600), advice)
    yield store, mail, advice, monitor
    store.close()


def observe(monitor, flow, at, **overrides):
    t = sample(discharge_lpm=flow, timestamp=at, message_id=at.isoformat(), **overrides)
    return monitor.observe(t, evaluate([t], NoModel()), now=at)


@pytest.mark.parametrize("flow,severity", [(70, "minor"), (50, "major"), (30, "critical")])
def test_first_alarm_sample_is_immediate(rig, flow, severity):
    store, mail, advice, monitor = rig
    alerts = observe(monitor, flow, datetime.now(timezone.utc))
    assert len(alerts) == 1
    assert alerts[0]["kind"] == "flow_" + severity
    assert alerts[0]["severity"] == severity
    assert len(mail.calls) == len(advice.calls) == 1
    assert "Synthetic" in alerts[0]["message"]
    assert "100.0 L/min" in alerts[0]["message"]
    assert "0.033 Wh/L" in alerts[0]["message"]
    assert "actual intensity" in alerts[0]["message"]
    if severity == "critical":
        assert "Immediate repair required" in alerts[0]["message"]


def test_equal_timestamp_distinct_messages_still_escalate(rig):
    store, mail, advice, monitor = rig
    base = datetime.now(timezone.utc)
    for index, flow in enumerate([70, 50, 30]):
        t = sample(message_id=f"same-timestamp-{index}", timestamp=base, discharge_lpm=flow)
        assert len(monitor.observe(t, evaluate([t], NoModel()), now=base)) == 1
        assert monitor.observe(t, evaluate([t], NoModel()), now=base) == []
    assert [a["severity"] for a in mail.calls] == ["minor", "major", "critical"]


def test_stages_dedupe_escalate_recover_and_restart(rig):
    store, mail, advice, monitor = rig
    base = datetime.now(timezone.utc)
    sequence = [100, 70, 65, 50, 45, 30, 20, 100, 70, 50, 30]
    for index, flow in enumerate(sequence):
        observe(monitor, flow, base + timedelta(seconds=index))
    assert [a["severity"] for a in mail.calls] == ["minor", "major", "critical"] * 2
    assert len(store.list_alerts()) == len(advice.calls) == 6
    assert all(a["email"]["state"] == "queued" for a in store.list_alerts())
    assert store.load_state("PUMP-01")["flow_profile_stage"] == "critical"

    restarted_store = Store(store.path)
    try:
        restarted = Monitor(restarted_store, mail, PolicyConfig(cooldown_s=3600), advice)
        assert observe(restarted, 30, base + timedelta(seconds=10)) == []
        assert observe(restarted, 35, base + timedelta(seconds=11)) == []
        assert observe(restarted, 100, base + timedelta(seconds=5)) == []
        assert observe(restarted, 30, base + timedelta(seconds=12)) == []
        observe(restarted, 100, base + timedelta(seconds=13))
        assert len(observe(restarted, 30, base + timedelta(seconds=14))) == 1
        assert len(restarted_store.list_alerts()) == 7
    finally:
        restarted_store.close()


def test_invalid_stopped_and_energy_only_samples_never_raise_flow_or_legacy_alerts(rig):
    store, mail, advice, monitor = rig
    base = datetime.now(timezone.utc)
    for index, overrides in enumerate([
        {"power_kw": 0, "current_a": 0},
        {"power_kw": 10, "current_a": 90},
        {"sensor_status": "missing", "discharge_lpm": None},
        {"pump_status": "standby", "discharge_lpm": 0},
        {"pump_status": "off", "discharge_lpm": 0},
        {"pump_status": "off", "discharge_lpm": 0},
    ]):
        flow = overrides.pop("discharge_lpm", 100)
        observe(monitor, flow, base + timedelta(seconds=index), **overrides)
    assert store.list_alerts() == []
    assert mail.calls == advice.calls == []


def test_stale_watchdog_remains_independent(rig):
    store, mail, advice, monitor = rig
    base = datetime.now(timezone.utc)
    observe(monitor, 30, base)
    stale = monitor.check_stale(base + timedelta(seconds=60))
    assert [a["kind"] for a in stale] == ["telemetry_stale"]
    assert monitor.check_stale(base + timedelta(seconds=90)) == []
    assert observe(monitor, 30, base + timedelta(seconds=91)) == []
    assert [a["kind"] for a in monitor.check_stale(base + timedelta(seconds=150))] == ["telemetry_stale"]


@pytest.mark.parametrize("values", [
    {"asset_id": "PUMP-01", "support_for": "PUMP-01"},
    {"asset_id": "PUMP-02", "support_for": "PUMP-01"},
    {"asset_id": "PUMP-03", "support_for": "PUMP-01", "pump_status": "standby"},
    {"asset_id": "PUMP-03", "support_for": "PUMP-01", "pump_status": "off"},
    {"asset_id": "PUMP-03", "support_for": "PUMP-01", "simulation_profile": None},
    {"asset_id": "PUMP-03", "support_for": "PUMP-02"},
    {"simulation_profile": "another-demo"},
])
def test_invalid_profile_support_is_rejected(values):
    with pytest.raises(ValidationError):
        sample(**values)


@pytest.mark.parametrize("power,current", [(None, None), (0, 0), (0.001, 0.01), (10, 90)])
def test_energy_and_current_never_determine_severity(power, current):
    for flow, status in [(90, "healthy"), (70, "minor"), (50, "major"), (30, "critical")]:
        result = evaluate([sample(discharge_lpm=flow, power_kw=power, current_a=current)], NoModel())
        assert result["status"] == status
        if power is None:
            assert result["energy_wh_per_l"] is None
        else:
            assert result["energy_wh_per_l"] == round(power * 1000 / (60 * flow), 6)
    assert evaluate([sample(discharge_lpm=0, power_kw=0)], NoModel())["energy_wh_per_l"] is None


@pytest.mark.parametrize("pump,sensor,flow,status", [
    ("running", "missing", None, "unknown"),
    ("running", "fault", 0, "unknown"),
    ("standby", "ok", 0, "standby"),
    ("off", "ok", 0, "off"),
    ("standby", "missing", None, "unknown"),
])
def test_sensor_and_stopped_rules_precede_classification(pump, sensor, flow, status):
    result = evaluate([sample(pump_status=pump, sensor_status=sensor, discharge_lpm=flow)], NoModel())
    assert result["status"] == status
    assert result["expected_flow_lpm"] is None
    assert "Synthetic" in result["recommendation"]


def test_running_null_flow_rejected_and_missing_inputs_are_unknown():
    with pytest.raises(ValidationError):
        sample(discharge_lpm=None)
    t = sample().model_copy(update={"discharge_lpm": None})
    assert evaluate([t], NoModel())["status"] == "unknown"
    assert evaluate([sample(speed_pct=20, static_head_m=20)], NoModel())["status"] == "healthy"


def test_unknown_sample_does_not_reset_last_valid_entry(rig):
    store, mail, advice, monitor = rig
    base = datetime.now(timezone.utc)
    observe(monitor, 30, base)
    assert observe(monitor, None, base + timedelta(seconds=1), sensor_status="missing") == []
    assert observe(monitor, 30, base + timedelta(seconds=2)) == []
    assert len(mail.calls) == 1


def test_stale_incoming_sample_never_enters_alarm_stage(rig):
    store, mail, advice, monitor = rig
    base = datetime.now(timezone.utc)
    t = sample(discharge_lpm=30, timestamp=base - timedelta(seconds=60))
    assert monitor.observe(t, evaluate([t], NoModel()), now=base) == []
    assert store.load_state("PUMP-01").get("flow_profile_stage") is None


@pytest.fixture
def api(rig, monkeypatch):
    store, mail, advice, monitor = rig
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "monitor", monitor)
    monkeypatch.setattr(main, "MODE", "live")
    monkeypatch.setattr(main, "STALE_SECONDS", 30)
    monkeypatch.setattr(main, "history", defaultdict(list))
    monkeypatch.setattr(main, "received", {})
    monkeypatch.setenv("DRAINGUARD_INGEST_KEY", "flow-test-only")
    with TestClient(main.app) as client:
        yield client


def post_sample(client, **values):
    payload = sample(**values).model_dump(mode="json")
    response = client.post("/api/v1/telemetry", json=payload, headers={"X-Ingest-Key": "flow-test-only"})
    assert response.status_code == 200
    return response.json()


def test_api_fixed_reference_priority_and_stage_entries(api):
    base = datetime.now(timezone.utc)
    for index, flow in enumerate([80, 79.999, 60, 59.999, 40, 39.999]):
        response = post_sample(api, message_id=f"stage-{index}", timestamp=base + timedelta(seconds=index),
                               discharge_lpm=flow, power_kw=flow * 60 * 0.02 / 1000)
        assert len(response["alerts"]) == (1 if index in (1, 3, 5) else 0)
    duplicate = post_sample(api, message_id="stage-5", timestamp=base + timedelta(seconds=5), discharge_lpm=39.999)
    assert duplicate["duplicate"] and duplicate["alerts"] == []
    post_sample(api, asset_id="PUMP-02", message_id="minor", discharge_lpm=70)
    post_sample(api, asset_id="PUMP-03", message_id="major", discharge_lpm=50)
    view = api.get("/api/v1/snapshot").json()
    assert [a["status"] for a in view["assets"]] == ["critical", "major", "minor"]
    critical = view["assets"][0]
    assert critical["expected_flow_lpm"] == 100
    assert critical["expected_energy_wh_per_l"] == 0.033
    assert critical["energy_wh_per_l"] == 0.02
    assert "Immediate repair required" in critical["recommendation"]
    assert critical["pump_status"] == "running" and critical["simulation_profile"] == "flow-demo-v1"
    history = api.get("/api/v1/assets/PUMP-01/history").json()
    assert {row["expected_flow_lpm"] for row in history} == {100.0}
    alerts = api.get("/api/v1/alerts").json()["alerts"]
    assert {a["kind"] for a in alerts} == {"flow_minor", "flow_major", "flow_critical"}


def test_api_late_stage_cannot_reset_or_raise(api):
    base = datetime.now(timezone.utc)
    post_sample(api, message_id="critical", timestamp=base, discharge_lpm=30)
    assert post_sample(api, message_id="late-healthy", timestamp=base - timedelta(seconds=1))["alerts"] == []
    assert post_sample(api, message_id="still-critical", timestamp=base + timedelta(seconds=1), discharge_lpm=30)["alerts"] == []
    assert len(api.get("/api/v1/alerts").json()["alerts"]) == 1


def test_api_rejects_physical_marker(api):
    payload = sample().model_dump(mode="json")
    payload["source"] = "physical"
    response = api.post("/api/v1/telemetry", json=payload, headers={"X-Ingest-Key": "flow-test-only"})
    assert response.status_code == 422


def test_backup_requires_current_fresh_marked_running_support_and_clears_on_recovery(api):
    base = datetime.now(timezone.utc)
    post_sample(api, message_id="primary-critical", timestamp=base, discharge_lpm=30)
    post_sample(api, asset_id="PUMP-03", message_id="backup-standby", timestamp=base, pump_status="standby", discharge_lpm=0, power_kw=0)
    view = api.get("/api/v1/snapshot").json()
    assert view["backup_support"]["active"] is False
    assert next(a for a in view["assets"] if a["asset_id"] == "PUMP-03")["status"] == "standby"
    post_sample(api, asset_id="PUMP-03", message_id="running-without-support", timestamp=base + timedelta(seconds=1))
    assert api.get("/api/v1/snapshot").json()["backup_support"]["active"] is False
    post_sample(api, asset_id="PUMP-03", message_id="support", timestamp=base + timedelta(seconds=2), support_for="PUMP-01")
    assert api.get("/api/v1/snapshot").json()["backup_support"] == {
        "active": True, "primary_asset_id": "PUMP-01", "backup_asset_id": "PUMP-03", "simulated": True,
    }
    post_sample(api, message_id="recovered", timestamp=base + timedelta(seconds=3), discharge_lpm=80)
    assert api.get("/api/v1/snapshot").json()["backup_support"]["active"] is False


@pytest.mark.parametrize("stale_asset", ["PUMP-01", "PUMP-03"])
def test_backup_inactive_if_either_asset_stale(api, stale_asset, monkeypatch):
    now = datetime.now(timezone.utc)
    post_sample(api, message_id="primary", timestamp=now - timedelta(seconds=60 if stale_asset == "PUMP-01" else 0), discharge_lpm=30)
    post_sample(api, asset_id="PUMP-03", message_id="backup", timestamp=now - timedelta(seconds=60 if stale_asset == "PUMP-03" else 0), support_for="PUMP-01")
    for mode in ("live", "demo"):
        monkeypatch.setattr(main, "MODE", mode)
        view = api.get("/api/v1/snapshot").json()
        assert view["backup_support"]["active"] is False
        stale = next(a for a in view["assets"] if a["asset_id"] == stale_asset)
        assert stale["stale"] and stale["status"] == "unknown"


def test_backup_inactive_with_faulty_or_unmarked_backup(api):
    now = datetime.now(timezone.utc)
    post_sample(api, message_id="primary", timestamp=now, discharge_lpm=30)
    post_sample(api, asset_id="PUMP-03", message_id="faulty-backup", timestamp=now, support_for="PUMP-01", sensor_status="fault")
    assert api.get("/api/v1/snapshot").json()["backup_support"]["active"] is False
    post_sample(api, asset_id="PUMP-03", message_id="legacy-backup", timestamp=now + timedelta(seconds=1), simulation_profile=None)
    assert api.get("/api/v1/snapshot").json()["backup_support"]["active"] is False


def wait_for_mail(mail):
    with mail.queue.all_tasks_done:
        # 20 s, not 5: a real TLS handshake against the in-test SMTP server
        # can outlast five seconds when the machine is busy.
        assert mail.queue.all_tasks_done.wait_for(lambda: mail.queue.unfinished_tasks == 0, timeout=20)


@pytest.mark.parametrize("tls", ["starttls", "ssl"])
def test_real_smtp_boundary_captures_stage_subjects_and_evidence(rig, monkeypatch, tls):
    store, _, advice, _ = rig
    store.set_settings({"alert_email": "ops@example.test", "email_enabled": True})
    captured = []

    class SmtpBoundary:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def starttls(self, **kwargs):
            pass

        def login(self, user, password):
            assert (user, password) == ("test-user", "test-only")

        def send_message(self, message):
            captured.append(message)
            return {}

    monkeypatch.setattr(smtplib, "SMTP", SmtpBoundary)
    monkeypatch.setattr(smtplib, "SMTP_SSL", SmtpBoundary)
    smtp = Smtp("smtp.example.test", 587, "test-user", "test-only", "alerts@example.test", tls)
    mail = Mailer(store, smtp)
    monitor = Monitor(store, mail, PolicyConfig(cooldown_s=3600), advice)
    base = datetime.now(timezone.utc)
    for index, flow in enumerate([70, 50, 30, 100, 70, 50, 30]):
        observe(monitor, flow, base + timedelta(seconds=index), power_kw=0.02 * 60 * flow / 1000)
    wait_for_mail(mail)
    assert len(captured) == 6
    for message, severity in zip(captured, ["MINOR", "MAJOR", "CRITICAL"] * 2):
        subject = str(message["Subject"])
        body = message.get_content()
        assert f"[DrainGuard {severity}]" in subject
        assert "Synthetic flow-demo-v1" in subject
        assert "0.033 Wh/L" in body and "actual intensity 0.02 Wh/L" in body
        assert "fixed expected flow 100.0 L/min" in body
        assert "no real pump control" in body
        if severity == "CRITICAL":
            assert "Immediate repair required" in subject and "Immediate repair required" in body
            assert "24 hours" not in body
    assert all(a["email"]["state"] == "sent" for a in store.list_alerts())
    restarted = Mailer(store, smtp)
    wait_for_mail(restarted)
    assert len(captured) == 6


@pytest.mark.parametrize("reason", ["disabled", "no-recipient", "no-smtp", "smtp-failed"])
def test_mail_skip_and_fail_states_are_truthful(rig, monkeypatch, reason):
    store, _, advice, _ = rig
    monkeypatch.delenv("DRAINGUARD_ALERT_TO", raising=False)
    store.set_settings({"alert_email": "" if reason == "no-recipient" else "ops@example.test", "email_enabled": reason != "disabled"})
    calls = []

    def fail_smtp(*args, **kwargs):
        calls.append(True)
        raise smtplib.SMTPException("test-only refusal")

    monkeypatch.setattr(smtplib, "SMTP", fail_smtp)
    smtp = Smtp("" if reason == "no-smtp" else "smtp.example.test", 587, "test-user", "test-only", "alerts@example.test", "starttls")
    mail = Mailer(store, smtp)
    monitor = Monitor(store, mail, advisor=advice)
    raised = observe(monitor, 30, datetime.now(timezone.utc))[0]
    wait_for_mail(mail)
    email = store.get_alert(raised["id"])["email"]
    assert email["state"] == ("failed" if reason == "smtp-failed" else "skipped")
    assert email["error"]
    assert len(calls) == (1 if reason == "smtp-failed" else 0)


def test_chat_prioritizes_current_critical_not_historical_or_standby_and_remains_advisory():
    assets = [
        {"asset_id": "PUMP-01", "status": "healthy", "pump_status": "running"},
        {"asset_id": "PUMP-02", "status": "major", "pump_status": "running"},
        {"asset_id": "PUMP-03", "status": "critical", "pump_status": "running", "simulation_profile": "flow-demo-v1", "source": "synthetic"},
        {"asset_id": "standby", "status": "standby", "pump_status": "standby"},
        {"asset_id": "minor", "status": "minor", "pump_status": "running"},
        {"asset_id": "stale", "status": "critical", "pump_status": "running", "stale": True},
    ]
    alerts = [{"asset_id": "PUMP-01", "kind": "flow_critical", "severity": "critical", "raised_at": "2026-12-01", "advice": "Old repair advice."}]
    context = build_context({"mode": "live", "assets": assets, "backup_support": {"active": False, "simulated": True}}, alerts, {})
    document = json.loads(context)
    assert [a["asset_id"] for a in document["assets"][:4]] == ["PUMP-03", "PUMP-02", "minor", "PUMP-01"]
    assert all(not a["maintenance_eligible"] for a in document["assets"][4:])
    assert document["alerts"][0]["historical"] is True
    captured = []

    def provider_boundary(request):
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "PUMP-03 requires immediate repair and operator attention. This is synthetic advisory data, not a control command."}}]})

    llm = Llm("https://provider.example.test/v1", "test-only", "test-model", transport=httpx.MockTransport(provider_boundary))
    reply = Chat(llm).ask("Which pump needs attention first?", context)
    assert "immediate repair" in reply
    system = captured[0]["messages"][0]["content"]
    assert "never a 24-hour" in system
    assert "historical" in system and "never issue physical" in system
    alert = {"asset_id": "PUMP-03", "kind": "flow_critical", "severity": "critical", "message": "Synthetic flow-demo-v1", "source": "synthetic"}
    assert llm.advise(alert)
    assert "Immediate repair required" in captured[1]["messages"][1]["content"]
    assert "never issue physical" in captured[1]["messages"][0]["content"]

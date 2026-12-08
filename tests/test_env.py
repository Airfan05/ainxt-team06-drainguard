import os

from backend.env import load_env


def test_load_env_reads_pairs_and_keeps_the_environment(tmp_path, monkeypatch):

    monkeypatch.delenv("DRAINGUARD_SKIP_ENV", raising=False)
    monkeypatch.delenv("DRAINGUARD_ALERT_TO", raising=False)
    monkeypatch.setenv("DRAINGUARD_SMTP_USER", "already-set")

    path = tmp_path / ".env"

    path.write_text(
        "# comment\n"
        "\n"
        "DRAINGUARD_ALERT_TO=ops@example.com\n"
        "export DRAINGUARD_SMTP_USER=from-file\n"
        "DRAINGUARD_SMTP_PASSWORD=\"abcd efgh ijkl mnop\"\n"
        "DRAINGUARD_SMTP_FROM='alerts@example.com'\n",
        encoding="utf-8"
    )

    load_env(path)

    assert os.environ["DRAINGUARD_ALERT_TO"] == "ops@example.com"
    assert os.environ["DRAINGUARD_SMTP_USER"] == "already-set"
    assert os.environ["DRAINGUARD_SMTP_PASSWORD"] == "abcd efgh ijkl mnop"
    assert os.environ["DRAINGUARD_SMTP_FROM"] == "alerts@example.com"


def test_load_env_can_be_switched_off(tmp_path, monkeypatch):

    monkeypatch.setenv("DRAINGUARD_SKIP_ENV", "1")
    monkeypatch.delenv("DRAINGUARD_ALERT_TO", raising=False)

    path = tmp_path / ".env"

    path.write_text(
        "DRAINGUARD_ALERT_TO=ops@example.com\n",
        encoding="utf-8"
    )

    load_env(path)

    assert "DRAINGUARD_ALERT_TO" not in os.environ

import os

from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def load_env(path=None):
    """Read KEY=value pairs from .env without overriding the real environment.

    Values are taken literally. Surrounding quotes are stripped. Blank lines
    and lines starting with # are ignored. Set DRAINGUARD_SKIP_ENV to opt out,
    which the test suite does so a developer's mailbox never reaches a test.
    """

    if os.environ.get("DRAINGUARD_SKIP_ENV"):
        return

    source = Path(path) if path else ROOT / ".env"

    if not source.is_file():
        return

    for raw in source.read_text(encoding="utf-8").splitlines():

        line = raw.strip()

        if not line or line.startswith("#"):
            continue

        if line.startswith("export "):
            line = line[len("export "):].lstrip()

        key, separator, value = line.partition("=")

        if not separator:
            continue

        key = key.strip()
        value = value.strip()

        if (
            len(value) >= 2
            and value[0] == value[-1]
            and value[0] in "\"'"
        ):
            value = value[1:-1]

        os.environ.setdefault(key, value)

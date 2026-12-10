import os
import tempfile

import pytest

# A developer's .env must never reach the test suite: it would switch the
# service into live mode and point it at a real mailbox.
os.environ["DRAINGUARD_SKIP_ENV"] = "1"

# Tests must never write into the operator's real database.
os.environ.setdefault(
    "DRAINGUARD_DB",
    os.path.join(
        tempfile.mkdtemp(prefix="drainguard-test-"),
        "test.db"
    )
)


@pytest.fixture(autouse=True)
def clean_history():
    from backend import main

    with main.store.lock:
        main.store.conn.execute("DELETE FROM telemetry")
        main.store.conn.commit()

    main.history.clear()
    main.received.clear()

    yield

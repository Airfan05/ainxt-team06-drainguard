import os

# A developer's .env must never reach the test suite: it would switch the
# service into live mode and point it at a real mailbox.
os.environ["DRAINGUARD_SKIP_ENV"] = "1"

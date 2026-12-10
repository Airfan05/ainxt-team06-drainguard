"""Store-and-forward gateway.

The simulator posts here instead of at the backend. Every accepted sample is on
disk before it is acknowledged, so stopping the backend for a minute loses
nothing and restoring it delivers the backlog in order, exactly once.
"""

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from pydantic import ValidationError

# Run as a script from 5g-gateway/, so the repo root must be importable.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.schemas import Telemetry


DEFAULT_PORT = 8005
DEFAULT_UPSTREAM = "http://127.0.0.1:8001"
DEFAULT_SPOOL = "data/spool"
DEFAULT_MAX_MB = 256


class Spool:

    def __init__(self, root, max_mb=DEFAULT_MAX_MB):

        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_bytes = int(max_mb) * 1024 * 1024

    def files(self):

        return sorted(
            path for path in self.root.glob("*.json")
            if path.is_file()
        )

    def write(self, message_id, body):

        name = f"{time.time_ns():020d}_{message_id}.json"
        target = self.root / name
        temp = self.root / f"{name}.tmp"

        temp.write_text(
            json.dumps(body),
            encoding="utf-8"
        )

        # Publish atomically: a half-written sample must never look spooled.
        os.replace(temp, target)

        return target

    def size(self):

        return sum(path.stat().st_size for path in self.files())

    def full(self):

        return self.size() >= self.max_bytes

    def oldest_age_s(self):

        files = self.files()

        if not files:
            return 0.0

        return round(time.time() - files[0].stat().st_mtime, 1)


class Gateway:

    def __init__(
        self,
        spool,
        upstream=DEFAULT_UPSTREAM,
        key="",
        send=None,
        max_backoff=30.0
    ):

        self.spool = spool
        self.upstream = upstream
        self.key = key
        self.send = send or self.send_http
        self.max_backoff = max_backoff

        self.sent = 0
        self.failed = 0
        self.last_error = None

        self.stop = threading.Event()

    def send_http(self, body):

        request = urllib.request.Request(
            f"{self.upstream.rstrip('/')}/api/v1/telemetry",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Ingest-Key": self.key
            },
            method="POST"
        )

        with urllib.request.urlopen(request, timeout=10.0) as response:
            return response.status

    def flush_once(self):

        delivered = 0

        for path in self.spool.files():

            try:
                body = json.loads(path.read_text(encoding="utf-8"))
                status = self.send(body)

            except (OSError, ValueError) as error:

                self.failed += 1
                self.last_error = f"{type(error).__name__}: {error}"

                # Stop the batch on the first failure so order is preserved.
                return delivered

            if 200 <= status < 300:
                path.unlink(missing_ok=True)
                self.sent += 1
                delivered += 1
            else:
                self.failed += 1
                self.last_error = f"upstream returned {status}"
                return delivered

        if delivered:
            self.last_error = None

        return delivered

    def status(self):

        return {
            "queued": len(self.spool.files()),
            "sent": self.sent,
            "failed": self.failed,
            "oldest_age_s": self.spool.oldest_age_s(),
            "upstream": self.upstream,
            "last_error": self.last_error
        }

    def run(self, poll=0.5):

        backoff = poll

        while not self.stop.is_set():

            delivered = self.flush_once()

            if delivered:
                backoff = poll
                continue

            if self.spool.files():
                backoff = min(self.max_backoff, max(poll, backoff * 2))
            else:
                backoff = poll

            self.stop.wait(backoff)


def make_handler(gateway):

    class Handler(BaseHTTPRequestHandler):

        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            return

        def _json(self, status, body):

            payload = json.dumps(body).encode("utf-8")

            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):

            if self.path == "/status":
                self._json(200, gateway.status())
                return

            self._json(404, {"detail": "Not found"})

        def do_POST(self):

            if self.path != "/api/v1/telemetry":
                self._json(404, {"detail": "Not found"})
                return

            length = int(self.headers.get("Content-Length") or 0)

            if length <= 0 or length > 65536:
                self._json(413, {"detail": "Body too large"})
                return

            raw = self.rfile.read(length)

            try:
                telemetry = Telemetry(**json.loads(raw))
            except (ValueError, ValidationError) as error:
                self._json(
                    422,
                    {"detail": f"Invalid telemetry: {error}"[:200]}
                )
                return

            if gateway.spool.full():
                # Refuse rather than drop: the simulator then logs a real failure.
                self._json(
                    503,
                    {"detail": "Spool full", **gateway.status()}
                )
                return

            gateway.spool.write(
                telemetry.message_id,
                telemetry.model_dump(mode="json")
            )

            self._json(200, {"queued": True, "message_id": telemetry.message_id})

    return Handler


def make_server(gateway, host="127.0.0.1", port=DEFAULT_PORT):

    server = ThreadingHTTPServer(
        (host, port),
        make_handler(gateway)
    )
    server.daemon_threads = True

    return server


def main():

    parser = argparse.ArgumentParser(
        prog="durable-gateway",
        description="Spool telemetry locally and forward it upstream."
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--upstream", default=os.getenv("DRAINGUARD_API_URL", DEFAULT_UPSTREAM))
    parser.add_argument("--spool", default=os.getenv("DRAINGUARD_SPOOL_DIR", DEFAULT_SPOOL))
    parser.add_argument("--max-mb", type=int, default=int(os.getenv("DRAINGUARD_SPOOL_MAX_MB", DEFAULT_MAX_MB)))
    parser.add_argument("--key", default=os.getenv("DRAINGUARD_INGEST_KEY", ""))

    args = parser.parse_args()

    gateway = Gateway(
        Spool(args.spool, args.max_mb),
        upstream=args.upstream,
        key=args.key
    )

    server = make_server(gateway, port=args.port)
    threading.Thread(target=gateway.run, daemon=True).start()

    print(
        f"gateway on http://127.0.0.1:{args.port} -> {args.upstream} "
        f"(spool {args.spool}, {args.max_mb} MB)",
        flush=True
    )

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        gateway.stop.set()
        server.server_close()


if __name__ == "__main__":
    main()

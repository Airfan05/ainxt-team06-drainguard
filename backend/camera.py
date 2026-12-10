"""Latest camera frame per asset, held in RAM.

A phone becomes the site camera by posting JPEG frames here. Only the newest
frame is kept: this is evidence of what the pump looked like, not a recorder.
"""

import base64
import io
import threading
import time

from collections import deque
from datetime import datetime, timedelta, timezone


try:
    from PIL import Image
except ImportError:  # pragma: no cover - optional dependency
    Image = None


MAX_BYTES = 400 * 1024
STALE_S = 15.0
RATE_WINDOW_S = 5.0
JPEG_MAGIC = b"\xff\xd8\xff"


class Camera:

    def __init__(self, stale_s=STALE_S):

        self.stale_s = stale_s
        self.frames = {}
        self.arrivals = {}
        self.lock = threading.RLock()

    def put(self, asset_id, jpeg, captured_at):

        now = time.monotonic()

        with self.lock:

            self.frames[asset_id] = {
                "jpeg": jpeg,
                "captured_at": captured_at,
                "bytes": len(jpeg),
                "received_mono": now
            }

            hits = self.arrivals.setdefault(asset_id, deque())
            hits.append((now, len(jpeg)))

            while hits and now - hits[0][0] > RATE_WINDOW_S:
                hits.popleft()

    def latest(self, asset_id):

        with self.lock:

            frame = self.frames.get(asset_id)

            if frame is None:
                return None

            age = time.monotonic() - frame["received_mono"]

            if age > self.stale_s:
                return None

            return dict(frame, age_s=round(age, 1))

    def fresh_enough(self, asset_id, max_age_s=10.0):

        with self.lock:

            frame = self.frames.get(asset_id)

            if frame is None:
                return None

            if time.monotonic() - frame["received_mono"] > max_age_s:
                return None

            return dict(frame)

    def link(self, asset_id=None):

        with self.lock:

            now = time.monotonic()

            keys = [asset_id] if asset_id else list(self.arrivals)

            total_bytes = 0
            total_frames = 0

            for key in keys:

                for moment, size in self.arrivals.get(key, ()):

                    if now - moment <= RATE_WINDOW_S:
                        total_bytes += size
                        total_frames += 1

            window = RATE_WINDOW_S

            return {
                "asset_id": asset_id,
                "fps": round(total_frames / window, 1),
                "kbps": round(total_bytes * 8 / window / 1000, 1),
                "window_s": window
            }


def decode(data):

    """Return (jpeg_bytes, error) - size is checked before decoding."""

    encoded = str(data or "")

    if len(encoded) * 3 // 4 > MAX_BYTES:
        return None, "Frame larger than 400 KB"

    try:
        jpeg = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        return None, "Frame is not valid base64"

    if len(jpeg) > MAX_BYTES:
        return None, "Frame larger than 400 KB"

    if not jpeg.startswith(JPEG_MAGIC):
        return None, "Frame is not a JPEG"

    # Magic bytes alone would accept a truncated or corrupt frame, and the
    # browser then draws nothing while the API claims a live picture.
    if Image is not None:

        try:
            with Image.open(io.BytesIO(jpeg)) as picture:
                picture.verify()

        except Exception:
            return None, "Frame is not a decodable JPEG"

    return jpeg, None

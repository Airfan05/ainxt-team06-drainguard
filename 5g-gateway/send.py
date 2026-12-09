import json
import os
import urllib.request

from datetime import datetime, timezone
from uuid import uuid4


def main():

    key = os.environ["DRAINGUARD_INGEST_KEY"]

    url = os.getenv(
        "DRAINGUARD_API_URL",
        "http://localhost:8000"
    )

    payload = {
        "schema_version": "1.0",
        "message_id": str(uuid4()),
        "asset_id": "PUMP-01",

        "timestamp": datetime.now(
            timezone.utc
        ).isoformat(),

        "source": "synthetic",
        "pump_status": "running",
        "sensor_status": "ok",

        "water_level_m": 1.0,
        "speed_pct": 100,
        "static_head_m": 3.0,

        "discharge_lpm": 95,
        "inflow_lpm": 55,

        # same pump as the simulator: 0.2 kW at 230 V, pf 0.8
        "power_kw": 0.2,
        "current_a": 1.09
    }

    request = urllib.request.Request(

        url + "/api/v1/telemetry",

        data=json.dumps(payload).encode(),

        headers={
            "Content-Type": "application/json",
            "X-Ingest-Key": key
        },

        method="POST"
    )

    with urllib.request.urlopen(
        request,
        timeout=10
    ) as response:

        print(response.read().decode())


if __name__ == "__main__":
    main()

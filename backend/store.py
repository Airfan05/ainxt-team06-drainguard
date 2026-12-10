import json
import os
import sqlite3
import threading

from datetime import datetime, timezone, timedelta


SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
    id TEXT PRIMARY KEY,
    asset_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL,
    deficit_pct REAL,
    expected_flow_lpm REAL,
    actual_flow_lpm REAL,
    message TEXT NOT NULL,
    source TEXT NOT NULL,
    raised_at TEXT NOT NULL,
    acked_at TEXT,
    email_state TEXT NOT NULL,
    email_to TEXT,
    email_error TEXT,
    advice TEXT
);
CREATE INDEX IF NOT EXISTS alerts_raised
    ON alerts (raised_at DESC);
CREATE TABLE IF NOT EXISTS asset_state (
    asset_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS telemetry (
    message_id TEXT PRIMARY KEY,
    asset_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    source TEXT NOT NULL,
    simulation_profile TEXT,
    pump_status TEXT NOT NULL,
    sensor_status TEXT NOT NULL,
    water_level_m REAL,
    speed_pct REAL,
    static_head_m REAL,
    discharge_lpm REAL,
    inflow_lpm REAL,
    power_kw REAL,
    current_a REAL,
    support_for TEXT,
    received_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS telemetry_asset_ts
    ON telemetry (asset_id, ts);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    asset_id TEXT NOT NULL,
    profile TEXT,
    seed INTEGER,
    onset_s REAL,
    started_at TEXT NOT NULL,
    ended_at TEXT
);
"""


class Store:

    def __init__(self, path):

        parent = os.path.dirname(
            os.path.abspath(path)
        )

        os.makedirs(parent, exist_ok=True)

        self.path = path
        self.lock = threading.RLock()

        self.conn = sqlite3.connect(
            path,
            check_same_thread=False
        )

        self.conn.row_factory = sqlite3.Row

        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.executescript(SCHEMA)
            self.migrate()
            self.conn.commit()

    def migrate(self):

        columns = {
            row["name"]
            for row in self.conn.execute(
                "PRAGMA table_info(alerts)"
            )
        }

        if "snapshot" not in columns:
            try:
                self.conn.execute(
                    "ALTER TABLE alerts ADD COLUMN snapshot TEXT"
                )
            except sqlite3.OperationalError as error:
                if "duplicate column" not in str(error).lower():
                    raise

        if "advice" not in columns:
            try:
                self.conn.execute(
                    "ALTER TABLE alerts ADD COLUMN advice TEXT"
                )
            except sqlite3.OperationalError as error:
                # Two processes can pass the check together.
                if "duplicate column" not in str(error).lower():
                    raise

    def close(self):

        with self.lock:
            self.conn.close()

    # Alerts

    def insert_alert(self, alert):

        with self.lock:

            self.conn.execute(
                """
                INSERT INTO alerts (
                    id, asset_id, kind, severity, status,
                    deficit_pct, expected_flow_lpm, actual_flow_lpm,
                    message, source, raised_at, acked_at,
                    email_state, email_to, email_error
                ) VALUES (
                    :id, :asset_id, :kind, :severity, :status,
                    :deficit_pct, :expected_flow_lpm, :actual_flow_lpm,
                    :message, :source, :raised_at, NULL,
                    :email_state, :email_to, NULL
                )
                """,
                alert
            )

            self.conn.commit()

        return self.get_alert(alert["id"])

    def get_alert(self, alert_id):

        with self.lock:

            row = self.conn.execute(
                "SELECT * FROM alerts WHERE id = ?",
                (alert_id,)
            ).fetchone()

        return to_alert(row) if row else None

    def list_alerts(self, limit=50):

        with self.lock:

            rows = self.conn.execute(
                """
                SELECT * FROM alerts
                ORDER BY raised_at DESC
                LIMIT ?
                """,
                (limit,)
            ).fetchall()

        return [to_alert(row) for row in rows]

    def queued_alerts(self, limit=50):

        with self.lock:

            rows = self.conn.execute(
                """
                SELECT * FROM alerts
                WHERE email_state = 'queued'
                ORDER BY raised_at ASC
                LIMIT ?
                """,
                (limit,)
            ).fetchall()

        return [to_alert(row) for row in rows]

    def states(self):

        with self.lock:

            rows = self.conn.execute(
                "SELECT asset_id, data FROM asset_state"
            ).fetchall()

        return [
            (row["asset_id"], json.loads(row["data"]))
            for row in rows
        ]

    def unread_count(self):

        with self.lock:

            row = self.conn.execute(
                """
                SELECT COUNT(*) AS n FROM alerts
                WHERE acked_at IS NULL
                """
            ).fetchone()

        return int(row["n"])

    def ack_alert(self, alert_id, when=None):

        when = when or datetime.now(
            timezone.utc
        ).isoformat()

        with self.lock:

            self.conn.execute(
                """
                UPDATE alerts SET acked_at = ?
                WHERE id = ? AND acked_at IS NULL
                """,
                (when, alert_id)
            )

            self.conn.commit()

        return self.get_alert(alert_id)

    def set_alert_email(self, alert_id, state, to, error):

        with self.lock:

            self.conn.execute(
                """
                UPDATE alerts
                SET email_state = ?, email_to = ?, email_error = ?
                WHERE id = ?
                """,
                (state, to, error, alert_id)
            )

            self.conn.commit()

    def set_alert_snapshot(self, alert_id, path):

        with self.lock:

            self.conn.execute(
                "UPDATE alerts SET snapshot = ? WHERE id = ?",
                (path, alert_id)
            )

            self.conn.commit()

    def set_alert_advice(self, alert_id, advice):

        with self.lock:

            self.conn.execute(
                "UPDATE alerts SET advice = ? WHERE id = ?",
                (advice, alert_id)
            )

            self.conn.commit()

    # Telemetry history

    def insert_telemetry(self, row):

        with self.lock:

            cursor = self.conn.execute(
                """
                INSERT OR IGNORE INTO telemetry (
                    message_id, asset_id, ts, source,
                    simulation_profile, pump_status, sensor_status,
                    water_level_m, speed_pct, static_head_m,
                    discharge_lpm, inflow_lpm, power_kw, current_a,
                    support_for, received_at
                ) VALUES (
                    :message_id, :asset_id, :ts, :source,
                    :simulation_profile, :pump_status, :sensor_status,
                    :water_level_m, :speed_pct, :static_head_m,
                    :discharge_lpm, :inflow_lpm, :power_kw, :current_a,
                    :support_for, :received_at
                )
                """,
                row
            )

            self.conn.commit()

        return cursor.rowcount == 1

    def telemetry_series(self, asset_id, since=None, limit=2000):

        query = (
            "SELECT * FROM telemetry WHERE asset_id = ?"
        )
        params = [asset_id]

        if since is not None:
            query += " AND ts > ?"
            params.append(since)

        query += " ORDER BY ts ASC LIMIT ?"
        params.append(limit)

        with self.lock:
            rows = self.conn.execute(
                query, params
            ).fetchall()

        return [dict(row) for row in rows]

    def telemetry_since(self, asset_id):

        with self.lock:

            row = self.conn.execute(
                """
                SELECT MAX(ts) AS ts FROM telemetry
                WHERE asset_id = ?
                """,
                (asset_id,)
            ).fetchone()

        return row["ts"] if row and row["ts"] else None

    def telemetry_count(self):

        with self.lock:

            row = self.conn.execute(
                "SELECT COUNT(*) AS n FROM telemetry"
            ).fetchone()

        return int(row["n"])

    def prune_telemetry(self, keep_days):

        if keep_days is None or keep_days <= 0:
            return 0

        cutoff = datetime.now(timezone.utc) - timedelta(
            days=keep_days
        )

        with self.lock:

            cursor = self.conn.execute(
                "DELETE FROM telemetry WHERE ts < ?",
                (cutoff.isoformat(),)
            )

            self.conn.commit()

        return cursor.rowcount

    # Demo runs (ground truth for lead time)

    def save_run(self, run):

        with self.lock:

            self.conn.execute(
                """
                INSERT INTO runs (
                    run_id, asset_id, profile, seed, onset_s,
                    started_at, ended_at
                ) VALUES (
                    :run_id, :asset_id, :profile, :seed, :onset_s,
                    :started_at, :ended_at
                )
                ON CONFLICT (run_id) DO UPDATE SET
                    profile = excluded.profile,
                    seed = excluded.seed,
                    onset_s = excluded.onset_s,
                    started_at = excluded.started_at
                """,
                run
            )

            self.conn.commit()

        return self.get_run(run["run_id"])

    def get_run(self, run_id):

        with self.lock:

            row = self.conn.execute(
                "SELECT * FROM runs WHERE run_id = ?",
                (run_id,)
            ).fetchone()

        return dict(row) if row else None

    def end_run(self, run_id, ended_at):

        with self.lock:

            self.conn.execute(
                "UPDATE runs SET ended_at = ? WHERE run_id = ?",
                (ended_at, run_id)
            )

            self.conn.commit()

        return self.get_run(run_id)

    def list_runs(self, limit=20):

        with self.lock:

            rows = self.conn.execute(
                """
                SELECT * FROM runs
                ORDER BY started_at DESC
                LIMIT ?
                """,
                (limit,)
            ).fetchall()

        return [dict(row) for row in rows]

    # Monitor state

    def load_state(self, asset_id):

        with self.lock:

            row = self.conn.execute(
                "SELECT data FROM asset_state WHERE asset_id = ?",
                (asset_id,)
            ).fetchone()

        return json.loads(row["data"]) if row else None

    def save_state(self, asset_id, data):

        with self.lock:

            self.conn.execute(
                """
                INSERT INTO asset_state (asset_id, data, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT (asset_id) DO UPDATE
                SET data = excluded.data,
                    updated_at = excluded.updated_at
                """,
                (
                    asset_id,
                    json.dumps(data),
                    datetime.now(timezone.utc).isoformat()
                )
            )

            self.conn.commit()

    # Settings

    def get_setting(self, key, default=None):

        with self.lock:

            row = self.conn.execute(
                "SELECT value FROM settings WHERE key = ?",
                (key,)
            ).fetchone()

        if row is None:
            return default

        return json.loads(row["value"])

    def set_settings(self, pairs):

        with self.lock:

            self.conn.executemany(
                """
                INSERT INTO settings (key, value)
                VALUES (?, ?)
                ON CONFLICT (key) DO UPDATE
                SET value = excluded.value
                """,
                [
                    (key, json.dumps(value))
                    for key, value in pairs.items()
                ]
            )

            self.conn.commit()


def to_alert(row):

    return {
        "id": row["id"],
        "asset_id": row["asset_id"],
        "kind": row["kind"],
        "severity": row["severity"],
        "status": row["status"],
        "deficit_pct": row["deficit_pct"],
        "expected_flow_lpm": row["expected_flow_lpm"],
        "actual_flow_lpm": row["actual_flow_lpm"],
        "message": row["message"],
        "source": row["source"],
        "raised_at": row["raised_at"],
        "acked_at": row["acked_at"],
        "advice": row["advice"],
        "snapshot": row["snapshot"] if "snapshot" in row.keys() else None,
        "email": {
            "state": row["email_state"],
            "to": row["email_to"],
            "error": row["email_error"]
        }
    }

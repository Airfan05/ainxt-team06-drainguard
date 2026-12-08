"use client";

import {
  useEffect,
  useState,
  useCallback
} from "react";

const API =
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000";

type Asset = {
  asset_id: string;
  expected_flow_lpm: number | null;
  actual_flow_lpm: number | null;
  deficit_pct: number | null;
  energy_wh_per_l: number | null;
  status: string;
  recommendation: string;
  source: string;
  stale: boolean;
  timestamp: string;
};

type Snapshot = {
  mode: string;
  assets: Asset[];
  storage: string;
  network_verified: boolean;
};

type Point = {
  timestamp: string;
  expected_flow_lpm: number | null;
  actual_flow_lpm: number | null;
  source: string;
};

const format = (
  n: number | null | undefined,
  digits = 1
) => (n == null ? "—" : n.toFixed(digits));

const scenarios = [
  "healthy",
  "deterioration",
  "storm",
  "startup",
  "sensor_fault",
  "repaired"
];

export default function Page() {
  const [snapshot, setSnapshot] =
    useState<Snapshot | null>(null);

  const [rows, setRows] =
    useState<Point[]>([]);

  const [asset, setAsset] =
    useState("PUMP-01");

  const [error, setError] =
    useState("");

  const [busy, setBusy] =
    useState(false);

  const [scenario, setScenario] =
    useState("deterioration");

  const refresh = useCallback(async () => {
    try {
      const response = await fetch(
        `${API}/api/v1/snapshot`,
        { cache: "no-store" }
      );

      if (!response.ok) {
        throw Error(`API ${response.status}`);
      }

      const data: Snapshot =
        await response.json();

      setSnapshot(data);

      if (
        data.assets.some(
          a => a.asset_id === asset
        )
      ) {
        const history = await fetch(
          `${API}/api/v1/assets/${asset}/history`,
          { cache: "no-store" }
        );

        if (!history.ok) {
          throw Error(
            `History ${history.status}`
          );
        }

        setRows(await history.json());

      } else {
        setRows([]);
      }

      setError("");

    } catch (e) {
      setError(String(e));
    }
  }, [asset]);

  useEffect(() => {
    void refresh();

    const timer = setInterval(
      () => void refresh(),
      5000
    );

    return () => clearInterval(timer);
  }, [refresh]);

  async function loadScenario(value: string) {
    setBusy(true);

    try {
      const response = await fetch(
        `${API}/api/v1/demo/replay?scenario=${
          encodeURIComponent(value)
        }`,
        { method: "POST" }
      );

      if (!response.ok) {
        throw Error(
          `Replay ${response.status}`
        );
      }

      setScenario(value);

      await refresh();

    } catch (e) {
      setError(String(e));

    } finally {
      setBusy(false);
    }
  }

  const selected = snapshot?.assets.find(
    a => a.asset_id === asset
  );

  const max = Math.max(
    110,
    ...rows.flatMap(p => [
      p.actual_flow_lpm || 0,
      p.expected_flow_lpm || 0
    ])
  );

  function chartLine(
    key:
      | "actual_flow_lpm"
      | "expected_flow_lpm"
  ) {
    let path = "";
    let pen = false;

    rows.forEach((point, i) => {
      const value = point[key];

      if (value === null) {
        pen = false;
        return;
      }

      const x =
        45 + i * 550 /
        Math.max(1, rows.length - 1);

      const y =
        220 - value / max * 190;

      path += `${
        pen ? "L" : "M"
      }${x},${y} `;

      pen = true;
    });

    return path;
  }

  return (
    <main>

      <header>
        <div>
          <small>
            AI NXT 2026 / TEAM 06 / CHALLENGE 04
          </small>

          <h1>
            DrainGuard<span>.</span>
          </h1>

          <p>
            Predictive Drainage Intelligence
          </p>
        </div>

        <div className="tag">
          {snapshot?.mode || "CONNECTING"}
          {" / PROTOTYPE"}
        </div>
      </header>

      {error && (
        <p role="alert" className="warning">
          Backend unavailable or request failed:
          {" "}{error}.
          Last displayed values may be stale.
        </p>
      )}

      <section className="controls">
        <label>
          Scenario

          <select
            disabled={
              busy || snapshot?.mode !== "demo"
            }
            value={scenario}
            onChange={e =>
              void loadScenario(e.target.value)
            }
          >
            {scenarios.map(s => (
              <option key={s} value={s}>
                {s.replaceAll("_", " ")}
              </option>
            ))}
          </select>
        </label>

        <button
          onClick={() => void refresh()}
        >
          Refresh telemetry
        </button>

        <small>
          Historical replay is synthetic.
          No verified 5G feed is connected
          to this starter.
        </small>
      </section>

      <div className="grid">

        <section>
          <h2>Asset priority</h2>

          {snapshot?.assets.map(a => (
            <button
              key={a.asset_id}
              className={
                "asset " +
                (
                  a.asset_id === asset
                    ? "active"
                    : ""
                )
              }
              onClick={() =>
                setAsset(a.asset_id)
              }
            >
              <span>{a.asset_id}</span>

              <span>
                {a.status.replaceAll("_", " ")}
                {" · "}
                {format(a.deficit_pct)}%
              </span>
            </button>
          ))}

          {snapshot?.assets.length === 0 && (
            <p>Waiting for gateway telemetry.</p>
          )}
        </section>

        <section>
          <h2>
            {asset} / Diagnostic evidence
          </h2>

          <div className="metrics">
            {[
              [
                "Expected flow",
                format(
                  selected?.expected_flow_lpm
                ) + " L/min"
              ],
              [
                "Actual flow",
                format(
                  selected?.actual_flow_lpm
                ) + " L/min"
              ],
              [
                "Flow deficit",
                format(
                  selected?.deficit_pct
                ) + "%"
              ],
              [
                "Energy intensity",
                format(
                  selected?.energy_wh_per_l,
                  3
                ) + " Wh/L"
              ]
            ].map(([label, value]) => (
              <div key={label}>
                <small>{label}</small>
                <strong>{value}</strong>
              </div>
            ))}
          </div>

          <p className="tag">
            {selected?.status || "NO DATA"}
            {" / "}
            {selected?.source || "—"}
            {selected?.stale ? " / STALE" : ""}
          </p>

          <p>
            {selected?.recommendation ||
              "No diagnosis available."}
          </p>

          <small>
            Advisory only. Physical intervention
            requires engineer approval.
          </small>
        </section>
      </div>

      <section>
        <h2>
          Healthy baseline vs observed flow
        </h2>

        <svg
          viewBox="0 0 640 260"
          role="img"
          aria-label="Predicted and actual flow chart"
        >
          {[0, 0.25, 0.5, 0.75, 1].map(i => (
            <g key={i}>
              <line
                x1="45"
                x2="595"
                y1={220 - i * 190}
                y2={220 - i * 190}
                stroke="#29404b"
              />

              <text
                x="5"
                y={225 - i * 190}
                fill="#a2b8c4"
                fontSize="11"
              >
                {Math.round(max * i)}
              </text>
            </g>
          ))}

          <path
            d={chartLine("expected_flow_lpm")}
            stroke="#55c9dc"
            strokeWidth="2"
            fill="none"
            strokeDasharray="6 4"
          />

          <path
            d={chartLine("actual_flow_lpm")}
            stroke="#eac16e"
            strokeWidth="2.5"
            fill="none"
          />

          <text
            x="45"
            y="248"
            fill="#a2b8c4"
            fontSize="11"
          >
            Earliest
          </text>

          <text
            x="550"
            y="248"
            fill="#a2b8c4"
            fontSize="11"
          >
            Latest
          </text>
        </svg>

        <small>
          CYAN: Expected flow ·
          AMBER: Observed flow.
          Missing readings create gaps.
          Historical replay uses synthetic data.
        </small>
      </section>

      <section>
        <h2>Remote inspection / 5G</h2>

        <p>
          Not connected — live video integration
          and network verification are pending.
        </p>

        <small>
          Awaiting Irfan's integration module.
        </small>
      </section>

      <footer>
        DRAINGUARD / AI NXT TEAM 06 /
        READ-ONLY DECISION SUPPORT /
        PROTOTYPE v0.1.0
      </footer>

    </main>
  );
}

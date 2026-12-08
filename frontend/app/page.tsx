"use client";

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState
} from "react";
import type { CSSProperties } from "react";
import Mascot from "./mascot";
import Welcome from "./welcome";

// Same-origin. next.config.ts proxies /api/v1 to the FastAPI service.
const API = "";

type Asset = {
  asset_id: string;
  expected_flow_lpm: number | null;
  actual_flow_lpm: number | null;
  deficit_pct: number | null;
  energy_wh_per_l: number | null;
  consecutive_deficit_samples: number;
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

const scenarios = [
  "healthy",
  "deterioration",
  "storm",
  "startup",
  "sensor_fault",
  "repaired"
];

const label = (value: string) => value.replaceAll("_", " ");

type Theme = "dark" | "light";

type View =
  | "overview"
  | "assets"
  | "flow"
  | "energy"
  | "replay"
  | "assistant"
  | "settings";

const VIEWS: { id: View; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "assets", label: "Assets" },
  { id: "flow", label: "Flow trend" },
  { id: "energy", label: "Energy" },
  { id: "replay", label: "Replay story" },
  { id: "assistant", label: "Assistant" },
  { id: "settings", label: "Settings" }
];

function ThemeOptions({
  theme,
  onChange,
  label: name
}: {
  theme: Theme;
  onChange: (theme: Theme) => void;
  label: string;
}) {
  return (
    <div className="theme-switch" role="group" aria-label={name}>
      <button
        type="button"
        className="theme-option"
        data-theme-option="dark"
        aria-label="Dark theme"
        aria-pressed={theme === "dark"}
        onClick={() => onChange("dark")}
      >
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d="M13 9.5A5.5 5.5 0 0 1 6.5 3a5.5 5.5 0 1 0 6.5 6.5Z" />
        </svg>
        <span className="theme-label">Dark</span>
      </button>

      <button
        type="button"
        className="theme-option"
        data-theme-option="light"
        aria-label="Light theme"
        aria-pressed={theme === "light"}
        onClick={() => onChange("light")}
      >
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="8" cy="8" r="3.2" />
          <path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M12.6 3.4l-1.1 1.1M4.5 11.5l-1.1 1.1" />
        </svg>
        <span className="theme-label">Light</span>
      </button>
    </div>
  );
}

function NavIcon({ id }: { id: View }) {
  return (
    <svg
      className="nav-icon"
      viewBox="0 0 16 16"
      aria-hidden="true"
    >
      {id === "overview" && (
        <>
          <rect x="2" y="2" width="5" height="5" rx="1" />
          <rect x="9" y="2" width="5" height="5" rx="1" />
          <rect x="2" y="9" width="5" height="5" rx="1" />
          <rect x="9" y="9" width="5" height="5" rx="1" />
        </>
      )}
      {id === "assets" && (
        <>
          <rect x="2.5" y="3" width="11" height="10" rx="1.5" />
          <path d="M5.5 6.5h5M5.5 9.5h5" />
        </>
      )}
      {id === "flow" && (
        <>
          <path d="M2 11.5 5.5 7l3 2 4.5-6" />
          <path d="M2 14h12" />
        </>
      )}
      {id === "energy" && (
        <path d="M9 2 4 9h3.2L6.5 14 12 7H8.6L9 2Z" />
      )}
      {id === "replay" && (
        <>
          <circle cx="8" cy="8" r="6" />
          <path d="M6.7 5.4v5.2L11 8 6.7 5.4Z" />
        </>
      )}
      {id === "settings" && (
        <>
          <path d="M2.5 5h11M2.5 11h11" />
          <circle cx="6" cy="5" r="1.6" />
          <circle cx="10.5" cy="11" r="1.6" />
        </>
      )}
    </svg>
  );
}

const format = (
  n: number | null | undefined,
  digits = 1
) => (n == null ? "—" : n.toFixed(digits));

const time = (date: Date) =>
  date.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit"
  });

const day = (iso: string) =>
  new Date(iso).toLocaleDateString([], {
    day: "numeric",
    month: "short"
  });

const tone = (status: string) =>
  status === "healthy"
    ? "ok"
    : status === "maintenance"
      ? "danger"
      : status === "watch" ||
          status === "capacity_exceeded"
        ? "warn"
        : "neutral";

function usePrefersReducedMotion() {
  const [reduced, setReduced] = useState(false);

  useEffect(() => {
    const query = matchMedia(
      "(prefers-reduced-motion: reduce)"
    );
    const update = () => setReduced(query.matches);

    update();
    query.addEventListener("change", update);

    return () => query.removeEventListener("change", update);
  }, []);

  return reduced;
}

// Reveals a value by counting to it. The final frame is always the
// exact number from the payload; nothing is derived or rounded away.
function useCountUp(
  value: number | null | undefined,
  duration = 420
) {
  const target = value ?? null;
  const [shown, setShown] = useState<number | null>(target);
  const settled = useRef<number | null>(target);
  const reduced = usePrefersReducedMotion();

  useEffect(() => {
    if (target === null) {
      settled.current = null;
      setShown(null);
      return;
    }

    if (reduced) {
      settled.current = target;
      setShown(target);
      return;
    }

    const from = settled.current ?? 0;

    if (from === target) {
      setShown(target);
      return;
    }

    let frame = 0;
    const start = performance.now();

    const step = (now: number) => {
      const t = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - t, 3);

      setShown(from + (target - from) * eased);

      if (t < 1) {
        frame = requestAnimationFrame(step);
      } else {
        settled.current = target;
        setShown(target);
      }
    };

    frame = requestAnimationFrame(step);

    return () => cancelAnimationFrame(frame);
  }, [target, duration, reduced]);

  return shown;
}

function seriesPath(
  rows: Point[],
  key: "expected_flow_lpm" | "actual_flow_lpm",
  x: (i: number) => number,
  y: (v: number) => number
) {
  const parts: string[] = [];
  let pen = false;

  rows.forEach((point, i) => {
    const value = point[key];

    if (value === null) {
      pen = false;
      return;
    }

    parts.push(
      `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(value).toFixed(1)}`
    );

    pen = true;
  });

  return parts.join(" ");
}

function seriesArea(
  rows: Point[],
  key: "expected_flow_lpm" | "actual_flow_lpm",
  x: (i: number) => number,
  y: (v: number) => number,
  base: number
) {
  const parts: string[] = [];
  let run: { i: number; value: number }[] = [];

  const flush = () => {
    if (run.length >= 2) {
      parts.push(
        `M${x(run[0].i).toFixed(1)},${base} ` +
          run
            .map(
              p =>
                `L${x(p.i).toFixed(1)},${y(p.value).toFixed(1)}`
            )
            .join(" ") +
          ` L${x(run[run.length - 1].i).toFixed(1)},${base} Z`
      );
    }

    run = [];
  };

  rows.forEach((point, i) => {
    const value = point[key];

    if (value === null) {
      flush();
      return;
    }

    run.push({ i, value });
  });

  flush();

  return parts.join(" ");
}

export default function Page() {
  const [snapshot, setSnapshot] =
    useState<Snapshot | null>(null);

  const [adviceByAsset, setAdviceByAsset] =
    useState<Record<string, string>>({});

  const [chatTurns, setChatTurns] = useState<
    { role: "you" | "assistant"; text: string }[]
  >([]);
  const [chatDraft, setChatDraft] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [chatError, setChatError] =
    useState<string | null>(null);

  async function askAssistant(event?: React.FormEvent) {
    event?.preventDefault();

    const question = chatDraft.trim();

    if (!question || chatBusy) return;

    setChatDraft("");
    setChatError(null);
    setChatTurns(previous => [
      ...previous,
      { role: "you", text: question }
    ]);
    setChatBusy(true);

    try {
      const response = await fetch(`${API}/api/v1/chat`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ message: question })
      });

      const body = await response.json().catch(() => null);

      if (!response.ok) {
        const detail =
          body && body.detail
            ? String(body.detail)
            : `Assistant ${response.status}`;
        throw Error(detail);
      }

      setChatTurns(previous => [
        ...previous,
        {
          role: "assistant",
          text: String(body?.reply ?? "")
        }
      ]);
    } catch (error) {
      setChatError(
        error instanceof Error ? error.message : String(error)
      );
    } finally {
      setChatBusy(false);
    }
  }

  const [rows, setRows] =
    useState<Point[]>([]);

  const [asset, setAsset] =
    useState("PUMP-01");

  const [error, setError] =
    useState("");

  const [busy, setBusy] =
    useState(false);

  const [refreshing, setRefreshing] =
    useState(false);

  const [pending, setPending] =
    useState<string | null>(null);

  const [scenario, setScenario] =
    useState("deterioration");

  const [theme, setTheme] =
    useState<Theme>("dark");

  const [collapsed, setCollapsed] =
    useState(false);

  const [view, setView] =
    useState<View>("overview");

  const [showWelcome, setShowWelcome] =
    useState(false);

  const h1Ref = useRef<HTMLHeadingElement>(null);
  const welcomeClosed = useRef(false);

  const [live, setLive] =
    useState(true);

  const [note, setNote] =
    useState("");

  const [updatedAt, setUpdatedAt] =
    useState<Date | null>(null);

  const sequence = useRef(0);

  const refresh = useCallback(async (manual = false) => {
    const mine = ++sequence.current;

    if (manual) setRefreshing(true);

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

      if (mine !== sequence.current) return;

      setSnapshot(data);

      // Model-written operator notes, when the backend has a model key set.
      // Each is two sentences of guidance; the rule-based text stays the alert.
      try {
        const notesResponse = await fetch(
          `${API}/api/v1/alerts`,
          { cache: "no-store" }
        );

        if (notesResponse.ok) {
          const payload: {
            alerts?: {
              asset_id: string;
              advice: string | null;
            }[];
          } = await notesResponse.json();

          const notes: Record<string, string> = {};

          for (const alert of payload.alerts ?? []) {
            if (alert.advice && alert.advice.trim()) {
              notes[alert.asset_id] = alert.advice.trim();
            }
          }

          if (mine === sequence.current) {
            setAdviceByAsset(notes);
          }
        }
      } catch {
        // A missing model key is not an error: the rule text still stands.
      }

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

        const points: Point[] =
          await history.json();

        if (mine !== sequence.current) return;

        setRows(points);
      } else {
        setRows([]);
      }

      setUpdatedAt(new Date());
      setError("");
    } catch (e) {
      if (mine !== sequence.current) return;

      setError(
        e instanceof Error ? e.message : String(e)
      );
    } finally {
      if (manual) setRefreshing(false);
    }
  }, [asset]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!live) return;

    const tick = () => {
      if (document.visibilityState === "visible") {
        void refresh();
      }
    };

    const timer = setInterval(tick, 5000);

    document.addEventListener("visibilitychange", tick);

    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [live, refresh]);

  // The pre-paint script in layout.tsx has already set the attribute.
  useEffect(() => {
    const root = document.documentElement;

    setTheme(
      root.dataset.theme === "light" ? "light" : "dark"
    );

    const query = matchMedia(
      "(prefers-color-scheme: light)"
    );

    // Follow the OS only while the user has not made an explicit choice.
    const onSystem = () => {
      let saved: string | null = null;

      try {
        saved = localStorage.getItem("drainguard.theme");
      } catch {}

      if (saved === "dark" || saved === "light") return;

      const next: Theme = query.matches
        ? "light"
        : "dark";

      root.dataset.theme = next;
      setTheme(next);
    };

    query.addEventListener("change", onSystem);

    return () =>
      query.removeEventListener("change", onSystem);
  }, []);

  const chooseTheme = useCallback((next: Theme) => {
    setTheme(next);

    document.documentElement.dataset.theme = next;

    try {
      localStorage.setItem("drainguard.theme", next);
    } catch {}

    // The sidebar and the top bar swap on theme change; keep keyboard
    // focus on the same option in the layout that is now visible.
    requestAnimationFrame(() => {
      if (document.activeElement !== document.body) return;

      const target = Array.from(
        document.querySelectorAll<HTMLButtonElement>(
          `button[data-theme-option="${next}"]`
        )
      ).find(option => option.offsetParent !== null);

      target?.focus();
    });
  }, []);

  // The pre-paint script in layout.tsx has already set the attribute.
  useEffect(() => {
    setCollapsed(
      document.documentElement.dataset.sidebar === "closed"
    );
  }, []);

  const toggleSidebar = useCallback(() => {
    const next =
      document.documentElement.dataset.sidebar === "closed"
        ? "open"
        : "closed";

    document.documentElement.dataset.sidebar = next;
    setCollapsed(next === "closed");

    try {
      localStorage.setItem("drainguard.sidebar", next);
    } catch {}
  }, []);

  // Skip the welcome cover once this browser session has seen it. The cover is
  // never server-rendered: if hydration fails on a device, there is nothing to
  // trap the user behind. This runs before paint, so there is no flash.
  useLayoutEffect(() => {
    try {
      if (
        sessionStorage.getItem("drainguard.welcome") !==
        "seen"
      ) {
        setShowWelcome(true);
      }
    } catch {
      setShowWelcome(true);
    }
  }, []);

  const closeWelcome = useCallback(() => {
    welcomeClosed.current = true;
    setShowWelcome(false);
    setView("overview");
  }, []);

  // Move focus after the cover is gone and the app is no longer inert.
  useEffect(() => {
    if (showWelcome || !welcomeClosed.current) return;

    requestAnimationFrame(() =>
      h1Ref.current?.focus({ preventScroll: true })
    );
  }, [showWelcome]);

  async function loadScenario(value: string) {
    setBusy(true);
    setPending(value);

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
      setNote(
        `Replayed ${label(value)} — synthetic history reseeded.`
      );

      await refresh();
    } catch (e) {
      setError(
        e instanceof Error ? e.message : String(e)
      );
    } finally {
      setBusy(false);
      setPending(null);
    }
  }

  const selected = snapshot?.assets.find(
    a => a.asset_id === asset
  );

  const flowMax = useMemo(() => {
    const values = [
      ...(snapshot?.assets ?? []).flatMap(a => [
        a.expected_flow_lpm ?? 0,
        a.actual_flow_lpm ?? 0
      ]),
      ...rows.flatMap(p => [
        p.expected_flow_lpm ?? 0,
        p.actual_flow_lpm ?? 0
      ])
    ];

    return Math.max(
      110,
      Math.ceil(Math.max(0, ...values) / 10) * 10
    );
  }, [snapshot, rows]);

  const x = useCallback(
    (i: number) =>
      45 + i * 550 / Math.max(1, rows.length - 1),
    [rows.length]
  );

  const y = useCallback(
    (v: number) => 220 - (v / flowMax) * 190,
    [flowMax]
  );

  const chart = useMemo(() => {
    let latest: { x: number; y: number; value: number } | null =
      null;

    for (let i = rows.length - 1; i >= 0; i--) {
      const value = rows[i].actual_flow_lpm;

      if (value !== null) {
        latest = { x: x(i), y: y(value), value };
        break;
      }
    }

    const readings = rows.filter(
      p =>
        p.expected_flow_lpm !== null ||
        p.actual_flow_lpm !== null
    ).length;

    return {
      expected: seriesPath(rows, "expected_flow_lpm", x, y),
      observed: seriesPath(rows, "actual_flow_lpm", x, y),
      area: seriesArea(rows, "actual_flow_lpm", x, y, 220),
      latest,
      latestExpected: rows[
        rows.length - 1
      ]?.expected_flow_lpm ?? null,
      readings
    };
  }, [rows, x, y]);

  // 40 px sparkline: the same observed series, no axes.
  const spark = useMemo(() => {
    const width = 300;
    const height = 40;
    const pad = 3;

    const sx = (i: number) =>
      rows.length === 1
        ? width / 2
        : i * width / Math.max(1, rows.length - 1);

    const sy = (v: number) =>
      height - pad - (v / flowMax) * (height - pad * 2);

    return {
      line: seriesPath(rows, "actual_flow_lpm", sx, sy),
      area: seriesArea(
        rows,
        "actual_flow_lpm",
        sx,
        sy,
        height
      )
    };
  }, [rows, flowMax]);

  const deficit = selected?.deficit_pct ?? null;
  const deficitShare = Math.min(
    100,
    Math.max(0, deficit ?? 0)
  );

  const expected = selected?.expected_flow_lpm ?? null;
  const actual = selected?.actual_flow_lpm ?? null;
  const share = expected !== null && expected > 0 && actual !== null
    ? Math.round(actual / expected * 100)
    : null;

  const delta =
    expected !== null && actual !== null
      ? actual - expected
      : null;

  const deltaText =
    delta === null
      ? "No expected-flow comparison available."
      : Math.abs(delta) < 0.05
        ? "In line with expected flow."
        : `${delta > 0 ? "+" : "−"}${Math.abs(delta).toFixed(1)} L/min ${delta > 0 ? "above" : "below"} expected`;

  const energy = selected?.energy_wh_per_l ?? null;
  const projectedEnergy =
    energy !== null &&
    actual !== null &&
    expected !== null &&
    actual > 0 &&
    expected > 0
      ? energy * actual / expected
      : null;
  const energyMax = Math.max(
    energy ?? 0,
    projectedEnergy ?? 0,
    0.0001
  );

  const shownExpected = useCountUp(expected);
  const shownActual = useCountUp(actual);
  const shownDeficit = useCountUp(deficit);
  const shownEnergy = useCountUp(energy);

  const stale = selected?.stale === true;
  const demo = snapshot?.mode === "demo";

  const [announcement, setAnnouncement] =
    useState("");

  const lastAnnouncement = useRef("");

  useEffect(() => {
    if (!selected) return;

    const key = `${selected.asset_id}|${selected.status}|${selected.stale}`;

    if (key === lastAnnouncement.current) return;

    const first = lastAnnouncement.current === "";

    lastAnnouncement.current = key;

    if (first) return;

    setAnnouncement(
      `${selected.asset_id} status ${label(selected.status)}. ` +
        `Observed ${format(selected.actual_flow_lpm)} of expected ` +
        `${format(selected.expected_flow_lpm)} litres per minute. ` +
        `Flow deficit ${format(selected.deficit_pct)} percent.` +
        (selected.stale ? " Telemetry is stale." : "")
    );
  }, [selected]);

  const chartLabel =
    `${asset} flow history, ${chart.readings} readings. ` +
    `Latest observed ${format(actual)} of expected ` +
    `${format(chart.latestExpected)} litres per minute. ` +
    `Flow deficit ${format(deficit)} percent. ` +
    `Status ${label(selected?.status ?? "unknown")}. ` +
    (selected?.stale
      ? "Telemetry is stale."
      : "Historical replay is synthetic.");

  const statusLine = busy
    ? `Replaying ${label(pending ?? scenario)}…`
    : !live
      ? "Auto-refresh paused — displayed values may be stale."
      : note;

  const pips = selected?.consecutive_deficit_samples ?? 0;

  const viewMeta: Record<View, { title: string; sub: string }> = {
    overview: {
      title: "Overview",
      sub: `${asset} selected · predictive drainage intelligence`
    },
    assets: {
      title: "Assets",
      sub: "Pump priority and the selected asset's evidence"
    },
    flow: {
      title: "Flow trend",
      sub: `Healthy baseline vs observed flow · ${asset}`
    },
    energy: {
      title: "Energy",
      sub: `Energy intensity for ${asset}`
    },
    replay: {
      title: "Replay story",
      sub: "Synthetic scenario replay · demo mode"
    },
    assistant: {
      title: "Assistant",
      sub: "Ask about the live dashboard state"
    },
    settings: {
      title: "Settings",
      sub: "Appearance, polling and scenario controls"
    }
  };

  const show = {
    flow: view === "overview" || view === "assets",
    deficit: view === "overview" || view === "assets",
    compare:
      view === "overview" ||
      view === "assets" ||
      view === "flow",
    assets: view === "overview" || view === "assets",
    chart:
      view === "overview" ||
      view === "flow" ||
      view === "replay",
    energy:
      view === "overview" ||
      view === "assets" ||
      view === "energy",
    advisory:
      view === "overview" ||
      view === "assets" ||
      view === "energy",
    remote: view === "overview",
    assistant: view === "assistant",
    settings: view === "settings"
  };

  const controlsVisible =
    view === "overview" ||
    view === "replay" ||
    view === "settings";

  const refreshButton = (extra: string) => (
    <button
      type="button"
      className={`btn ${extra}`}
      disabled={refreshing}
      aria-busy={refreshing}
      onClick={() => void refresh(true)}
    >
      Refresh telemetry
    </button>
  );

  return (
    <>
      {showWelcome && <Welcome onDone={closeWelcome} />}

      <div className="app" inert={showWelcome}>

      <aside className="sidebar">
        <div className="side-top">
          <span className="brand">
            <Mascot size={28} mood="idle" />
            <span className="brand-name">DrainGuard</span>
          </span>

          <button
            type="button"
            className="collapse-btn"
            aria-expanded={!collapsed}
            aria-label={
              collapsed
                ? "Expand sidebar"
                : "Collapse sidebar"
            }
            title={
              collapsed
                ? "Expand sidebar"
                : "Collapse sidebar"
            }
            onClick={toggleSidebar}
          >
            <svg
              className="collapse-icon"
              viewBox="0 0 16 16"
              aria-hidden="true"
            >
              <path d="M10 3 5 8l5 5" />
            </svg>
          </button>
        </div>

        <p className="brand-sub">Operations Centre</p>

        <nav className="side-nav" aria-label="Primary">
          {VIEWS.map(item => (
            <button
              key={item.id}
              type="button"
              className="side-link"
              aria-label={item.label}
              title={item.label}
              aria-current={
                view === item.id ? "page" : undefined
              }
              onClick={() => setView(item.id)}
            >
              <NavIcon id={item.id} />
              <span className="nav-label">{item.label}</span>
            </button>
          ))}
        </nav>

        <div className="sidebar-bottom">
          <ThemeOptions
            theme={theme}
            onChange={chooseTheme}
            label="Theme"
          />

          <div
            className="sidebar-foot"
            title="Software simulation · synthetic data"
          >
            <span className="sim-dot" aria-hidden="true" />
            <span className="foot-label">
              Software simulation · synthetic data
            </span>
          </div>
        </div>
      </aside>

      <div className="shell">

        <main id="top">

          <div className="page-head">
            <div>
              <p className="page-kicker">DrainGuard operations</p>
              <h1 ref={h1Ref} tabIndex={-1}>{viewMeta[view].title}</h1>
              <p className="page-sub">
                {viewMeta[view].sub}
              </p>
            </div>

            <div className="page-meta">
              <span className="mode-pill">
                <span
                  className={
                    "live-dot " + (live ? "is-live" : "is-held")
                  }
                  aria-hidden="true"
                />
                {snapshot?.mode || "connecting"} / prototype
              </span>

              <span>
                {updatedAt
                  ? `Last fetch ${time(updatedAt)}`
                  : "No fetch yet"}
              </span>

              <span>
                {live ? "Polling every 5 s" : "Auto-refresh paused"}
              </span>

              <span className="sim-caption">
                Software simulation · synthetic data
              </span>
            </div>
          </div>

          <div
            role="alert"
            aria-atomic="true"
            className={error ? "alert" : "sr-only"}
          >
            {error
              ? `Backend unavailable or request failed: ${error}. Last displayed values may be stale.`
              : null}
          </div>

          <p className="sr-only" role="status" aria-live="polite">
            {announcement}
          </p>

          {controlsVisible && (
          <section
            id="replay"
            className="controls"
            aria-label="Scenario and refresh controls"
            aria-busy={busy || refreshing}
          >
            <label className="field">
              <span className="field-label">Scenario</span>

              <select
                disabled={busy || !demo}
                value={pending ?? scenario}
                aria-describedby="scenario-hint"
                onChange={e =>
                  void loadScenario(e.target.value)
                }
              >
                {scenarios.map(s => (
                  <option key={s} value={s}>
                    {label(s)}
                  </option>
                ))}
              </select>
            </label>

            {(view === "overview" || view === "replay") && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !demo}
              aria-busy={busy}
              onClick={() =>
                void loadScenario(pending ?? scenario)
              }
            >
              Replay scenario
            </button>
            )}

            {(view === "overview" || view === "replay") && (
            <button
              type="button"
              className="btn btn-quiet"
              disabled={busy || !demo}
              title="Replay the default deterioration scenario and reseed the synthetic history"
              onClick={() =>
                void loadScenario("deterioration")
              }
            >
              Reset demo
            </button>
            )}

            {(view === "overview" || view === "settings") && (
            <button
              type="button"
              className="btn btn-quiet"
              onClick={() => setLive(v => !v)}
            >
              {live
                ? "Pause auto-refresh"
                : "Resume auto-refresh"}
            </button>
            )}

            {(view === "overview" || view === "settings") &&
              refreshButton("refresh-inline")}

            <p id="scenario-hint" className="fine">
              Scenario replay is available in demo mode only.
              Historical replay is synthetic; no verified 5G feed
              is connected to this starter.
            </p>

            <p className="status-line" role="status" aria-live="polite">
              {statusLine}
            </p>
          </section>
          )}

          <div
            className="grid"
            id="detail-cards"
            data-view={view}
          >

            {show.flow && (
            <section
              className="card c-flow"
              style={{ "--i": 0 } as CSSProperties}
              aria-labelledby="current-flow-title"
            >
              <div className="card-head">
                <h2 id="current-flow-title">Current flow</h2>
                <span className="card-plus" aria-hidden="true">+</span>
              </div>

              <p className="hero-value">
                <span>{format(shownActual)}</span>
                <small>L/min</small>
              </p>

              <p className="hero-delta">{deltaText}</p>

              <p className="spark-note">
                Observed over the last {rows.length} samples
              </p>

              {spark.line ? (
                <svg
                  className="spark"
                  viewBox="0 0 300 40"
                  preserveAspectRatio="none"
                  aria-hidden="true"
                >
                  <path
                    className="spark-area"
                    d={spark.area}
                  />
                  <path
                    className="spark-line"
                    d={spark.line}
                  />
                </svg>
              ) : (
                <div className="empty-state">
                  <Mascot size={72} mood="idle" />
                  <p className="card-note">No readings yet.</p>
                </div>
              )}
            </section>
            )}

            {show.deficit && (
            <section
              className="card c-deficit"
              style={{ "--i": 1 } as CSSProperties}
              aria-labelledby="deficit-title"
            >
              <div className="card-head">
                <h2 id="deficit-title">Flow deficit</h2>
                <span className="card-plus" aria-hidden="true">+</span>
              </div>

              <div className="donut-wrap">
                <svg
                  className="donut"
                  viewBox="0 0 140 140"
                  role="img"
                  aria-label={
                    deficit === null
                      ? "Flow deficit not reported."
                      : `Flow deficit ${format(deficit)} percent of expected flow. Watch threshold 15 percent. ${pips} consecutive deficit samples, maintenance threshold 3.`
                  }
                >
                  <circle
                    className="donut-track"
                    cx="70"
                    cy="70"
                    r="52"
                    pathLength={100}
                  />

                  <circle
                    key={deficit ?? "none"}
                    className="donut-value"
                    data-tone={tone(
                      selected?.status ?? "unknown"
                    )}
                    cx="70"
                    cy="70"
                    r="52"
                    pathLength={100}
                    style={{
                      "--offset": 100 - deficitShare
                    } as CSSProperties}
                  />

                  <line
                    className="donut-tick"
                    x1="70"
                    y1="1"
                    x2="70"
                    y2="11"
                    transform="rotate(54 70 70)"
                  />

                  <text
                    className="donut-centre"
                    x="70"
                    y="69"
                    textAnchor="middle"
                  >
                    {deficit === null
                      ? "—"
                      : `${format(shownDeficit, 1)}%`}
                  </text>

                  <text
                    className="donut-label"
                    x="70"
                    y="85"
                    textAnchor="middle"
                  >
                    deficit
                  </text>
                </svg>
              </div>

              <p className="pips">
                {`${pips} consecutive samples · maintenance at 3`}
                <span className="pip-row" aria-hidden="true">
                  {[0, 1, 2].map(i => (
                    <span
                      key={i}
                      className={i < pips ? "pip is-on" : "pip"}
                    />
                  ))}
                </span>
              </p>

              <p className="card-note">
                Watch threshold marked at 15% on the ring.
              </p>
            </section>
            )}

            {show.compare && (
            <section
              className="card c-compare"
              style={{ "--i": 2 } as CSSProperties}
              aria-labelledby="compare-title"
            >
              <div className="card-head">
                <h2 id="compare-title">Expected vs observed</h2>
                <span className="card-unit">L/min</span>
              </div>

              <div className="bar-list">
                <div className="bar-row">
                  <span className="bar-label">Expected</span>
                  <span className="bar-track" aria-hidden="true">
                    <span
                      key={`e-${expected ?? "none"}`}
                      className="bar-fill expected"
                      style={{
                        "--v": Math.min(
                          1,
                          Math.max(0, (expected ?? 0) / flowMax)
                        )
                      } as CSSProperties}
                    />
                  </span>
                  <span className="bar-value">
                    {format(shownExpected)}
                  </span>
                </div>

                <div className="bar-row">
                  <span className="bar-label">Observed</span>
                  <span className="bar-track" aria-hidden="true">
                    <span
                      key={`a-${actual ?? "none"}`}
                      className="bar-fill observed"
                      style={{
                        "--v": Math.min(
                          1,
                          Math.max(0, (actual ?? 0) / flowMax)
                        )
                      } as CSSProperties}
                    />
                  </span>
                  <span className="bar-value">
                    {format(shownActual)}
                  </span>
                </div>
              </div>

              <p className="card-note">
                {share === null
                  ? "Observed share of expected unavailable."
                  : `Observed is ${share}% of expected, derived from the two flows.`}
              </p>
            </section>
            )}

            {show.assets && (
            <section
              className="card c-assets"
              id="asset-priority"
              style={{ "--i": 3 } as CSSProperties}
              aria-labelledby="assets-title"
            >
              <div className="card-head">
                <h2 id="assets-title">Asset priority</h2>
                <span className="card-unit">
                  {snapshot?.assets.length ?? 0} assets
                </span>
              </div>

              <div
                className="asset-list"
                role="group"
                aria-label="Pumps"
              >
                {snapshot?.assets.map(a => (
                  <button
                    key={a.asset_id}
                    type="button"
                    className="asset-row"
                    aria-pressed={a.asset_id === asset}
                    aria-controls="detail-cards"
                    aria-label={
                      `${a.asset_id}, ${label(a.status)}, ` +
                      (a.deficit_pct == null
                        ? "no deficit reading"
                        : `${format(a.deficit_pct)} percent deficit`)
                    }
                    onClick={() => setAsset(a.asset_id)}
                  >
                    <span
                      className="status-dot"
                      data-tone={tone(a.status)}
                      aria-hidden="true"
                    />

                    <span className="asset-name">
                      {a.asset_id}
                    </span>

                    <span className="asset-status" aria-hidden="true">
                      {label(a.status)}
                    </span>

                    <span className="asset-deficit" aria-hidden="true">
                      {format(a.deficit_pct)}%
                    </span>

                    <span className="chevron" aria-hidden="true">
                      ›
                    </span>
                  </button>
                ))}
              </div>

              {snapshot?.assets.length === 0 && (
                <p className="card-note">
                  Waiting for gateway telemetry.
                </p>
              )}

              <p className="card-foot">
                The selected row drives the flow cards and the trend
                chart.
              </p>
            </section>
            )}

            {show.chart && (
            <section
              className="card c-chart"
              id="flow-trend"
              style={{ "--i": 4 } as CSSProperties}
              aria-labelledby="trend-title"
            >
              <div className="card-head">
                <h2 id="trend-title">
                  Healthy baseline vs observed flow · {asset}
                </h2>
                <span className="card-chip">synthetic replay</span>
              </div>

              <ul className="legend">
                <li>
                  <span className="key expected" aria-hidden="true" />
                  Expected flow (dashed)
                </li>

                <li>
                  <span className="key observed" aria-hidden="true" />
                  Observed flow
                </li>

                <li className="legend-note">
                  {rows.length
                    ? `${rows.length} samples · ${day(
                        rows[0].timestamp
                      )} to ${day(
                        rows[rows.length - 1].timestamp
                      )}`
                    : "no samples yet"}
                </li>
              </ul>

              <svg
                className="trend-chart"
                key={`${asset}-${rows[0]?.timestamp ?? "empty"}`}
                viewBox="0 0 640 260"
                role="img"
                aria-label={chartLabel}
              >
                <defs>
                  <linearGradient
                    id="observed-fill"
                    x1="0"
                    y1="0"
                    x2="0"
                    y2="1"
                  >
                    <stop
                      offset="0"
                      className="area-stop-a"
                    />
                    <stop
                      offset="1"
                      className="area-stop-b"
                    />
                  </linearGradient>
                </defs>

                <text className="axis-unit" x="5" y="12">
                  L/min
                </text>

                {[0, 0.25, 0.5, 0.75, 1].map(i => (
                  <g key={i}>
                    <line
                      className="grid-line"
                      x1="45"
                      x2="595"
                      y1={220 - i * 190}
                      y2={220 - i * 190}
                    />

                    <text
                      x="38"
                      y={225 - i * 190}
                      textAnchor="end"
                    >
                      {Math.round(flowMax * i)}
                    </text>
                  </g>
                ))}

                <g className="chart-plot">
                  <path
                    className="chart-area"
                    d={chart.area}
                    fill="url(#observed-fill)"
                  />

                  <path
                    className="chart-line expected"
                    d={chart.expected}
                  />

                  <path
                    className="chart-line observed"
                    d={chart.observed}
                  />

                  {chart.latest && (
                    <g>
                      <line
                        className="latest-guide"
                        x1={chart.latest.x}
                        x2={chart.latest.x}
                        y1="30"
                        y2="220"
                      />

                      <circle
                        className="latest-dot"
                        cx={chart.latest.x}
                        cy={chart.latest.y}
                        r="4"
                      />

                      <text
                        className="latest-value"
                        x={
                          chart.latest.x +
                          (chart.latest.x > 540 ? -8 : 8)
                        }
                        y={chart.latest.y - 8}
                        textAnchor={
                          chart.latest.x > 540 ? "end" : "start"
                        }
                      >
                        {format(chart.latest.value)}
                      </text>
                    </g>
                  )}

                  {chart.readings === 0 && (
                    <text
                      className="empty"
                      x="320"
                      y="130"
                      textAnchor="middle"
                    >
                      No flow readings for {asset}.
                    </text>
                  )}
                </g>

                <text x="45" y="248">
                  Earliest
                </text>

                <text x="550" y="248">
                  Latest
                </text>
              </svg>

              <small className="caption">
                Dashed: healthy expected flow. Solid: observed
                flow. Missing readings create gaps. Historical
                replay uses synthetic data.
              </small>
            </section>
            )}

            {show.energy && (
            <section
              className="card c-energy"
              id="energy"
              style={{ "--i": 5 } as CSSProperties}
              aria-labelledby="energy-title"
            >
              <div className="card-head">
                <h2 id="energy-title">Energy intensity</h2>
                <span className="card-unit">Wh/L</span>
              </div>

              <p className="hero-value">
                <span>{format(shownEnergy, 3)}</span>
                <small>Wh/L</small>
              </p>

              <div className="bar-list">
                <div className="bar-row">
                  <span className="bar-label">Observed</span>
                  <span className="bar-track" aria-hidden="true">
                    <span
                      key={`en-${energy ?? "none"}`}
                      className="bar-fill observed"
                      style={{
                        "--v": Math.min(
                          1,
                          Math.max(0, (energy ?? 0) / energyMax)
                        )
                      } as CSSProperties}
                    />
                  </span>
                  <span className="bar-value">
                    {format(energy, 3)}
                  </span>
                </div>

                <div className="bar-row">
                  <span className="bar-label">At expected</span>
                  <span className="bar-track" aria-hidden="true">
                    <span
                      key={`pe-${projectedEnergy ?? "none"}`}
                      className="bar-fill expected"
                      style={{
                        "--v": Math.min(
                          1,
                          Math.max(
                            0,
                            (projectedEnergy ?? 0) / energyMax
                          )
                        )
                      } as CSSProperties}
                    />
                  </span>
                  <span className="bar-value">
                    {format(projectedEnergy, 3)}
                  </span>
                </div>
              </div>

              <p className="card-note">
                {projectedEnergy === null
                  ? "Expected flow unavailable, so no projection is shown."
                  : "Projected from the current power draw at expected flow — derived, not a measured healthy baseline."}
              </p>
            </section>
            )}

            {show.advisory && (
            <section
              className="card c-advisory"
              style={{ "--i": 6 } as CSSProperties}
              aria-labelledby="advisory-title"
            >
              <div className="card-head">
                <h2 id="advisory-title">Advisory</h2>
                <span
                  className="status-pill"
                  data-tone={
                    stale
                      ? "neutral"
                      : tone(selected?.status ?? "unknown")
                  }
                >
                  <span
                    className="status-dot"
                    data-tone={
                      stale
                        ? "neutral"
                        : tone(selected?.status ?? "unknown")
                    }
                    aria-hidden="true"
                  />
                  {stale
                    ? "stale"
                    : label(selected?.status ?? "no data")}
                </span>
              </div>

              <p className="advisory-text">
                {selected?.recommendation ||
                  "No diagnosis available."}
              </p>

              {selected && adviceByAsset[selected.asset_id] && (
                <p className="advisory-model">
                  <span className="advisory-model-tag">
                    Model note
                  </span>
                  {adviceByAsset[selected.asset_id]}
                </p>
              )}

              <p className="card-note">
                {`Status: ${label(selected?.status ?? "no data")}. ` +
                  `Source: ${selected?.source || "none"}. ` +
                  `${pips} consecutive deficit samples.` +
                  (stale
                    ? " Reading is older than the freshness threshold."
                    : "")}
              </p>

              <p className="advisory-line">
                Advisory only. Physical intervention requires
                engineer approval.
              </p>
            </section>
            )}

            {show.remote && (
            <section
              className="card c-remote"
              id="remote"
              style={{ "--i": 7 } as CSSProperties}
              aria-labelledby="remote-title"
            >
              <div className="card-head">
                <h2 id="remote-title">Remote inspection</h2>
                <span className="status-pill" data-tone="neutral">
                  <span
                    className="status-dot"
                    data-tone="neutral"
                    aria-hidden="true"
                  />
                  {snapshot?.network_verified
                    ? "verified"
                    : "not connected"}
                </span>
              </div>

              <p className="remote-text">
                {snapshot?.network_verified
                  ? "Connected — live inspection feed verified."
                  : "Not connected — live video integration and network verification are pending."}
              </p>

              <p className="card-note">
                No real 5G link, video feed or measured network
                performance is represented here.
              </p>
            </section>
            )}

            {show.assistant && (
              <section
                className="card c-assistant"
                style={{ "--i": 6 } as CSSProperties}
                aria-labelledby="assistant-title"
              >
                <div className="section-head">
                  <h2 id="assistant-title">Assistant</h2>
                  <span className="chip">live state</span>
                </div>

                <div className="chat-log" role="log" aria-live="polite">
                  {chatTurns.length === 0 && !chatBusy && (
                    <p className="chat-empty">
                      Ask about the pumps on screen: which to fix
                      first, why a deficit is climbing, or what the
                      last alert means.
                    </p>
                  )}

                  {chatTurns.map((turn, index) => (
                    <p
                      key={index}
                      className={`chat-turn chat-${turn.role}`}
                    >
                      <span className="chat-who">
                        {turn.role === "you" ? "You" : "Assistant"}
                      </span>
                      {turn.text}
                    </p>
                  ))}

                  {chatBusy && (
                    <p className="chat-turn chat-assistant">
                      <span className="chat-who">Assistant</span>
                      Thinking...
                    </p>
                  )}
                </div>

                {chatError && (
                  <p className="chat-error" role="alert">
                    {chatError}
                  </p>
                )}

                <form className="chat-form" onSubmit={askAssistant}>
                  <label className="sr-only" htmlFor="chat-input">
                    Question for the assistant
                  </label>
                  <input
                    id="chat-input"
                    className="chat-input"
                    value={chatDraft}
                    onChange={event =>
                      setChatDraft(event.target.value)
                    }
                    placeholder="Ask about the live state..."
                    maxLength={2000}
                    autoComplete="off"
                  />
                  <button
                    type="submit"
                    className="btn btn-primary"
                    disabled={chatBusy || !chatDraft.trim()}
                  >
                    Send
                  </button>
                </form>

                <p className="card-note">
                  Answers are written by the model from the current
                  snapshot and alerts. Advisory only: it cannot
                  command a pump, and it is off when the server has
                  no model key.
                </p>
              </section>
            )}

            {show.settings && (
            <section
              className="card c-settings"
              style={{ "--i": 8 } as CSSProperties}
              aria-labelledby="settings-title"
            >
              <div className="card-head">
                <h2 id="settings-title">Appearance</h2>
                <span className="card-unit">theme</span>
              </div>

              <ThemeOptions
                theme={theme}
                onChange={chooseTheme}
                label="Theme, settings view"
              />

              <p className="card-note">
                Saved in this browser. Until you choose, the
                system preference decides.
              </p>

              <p className="card-note">
                {live
                  ? "Auto-refresh is on: polling every 5 s."
                  : "Auto-refresh is paused."}
                {" "}
                Last fetch{" "}
                {updatedAt ? time(updatedAt) : "not yet"}.
              </p>
            </section>
            )}

          </div>

          <footer>
            DRAINGUARD / AI NXT TEAM 06 /
            READ-ONLY DECISION SUPPORT /
            PROTOTYPE v0.1.0
          </footer>

        </main>
      </div>
      </div>
    </>
  );
}

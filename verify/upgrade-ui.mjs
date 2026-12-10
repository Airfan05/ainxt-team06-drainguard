// Browser checks for the upgraded cards only: measured uplink, camera, flood.
// Usage: node verify/upgrade-ui.mjs [app-url]  (default http://localhost:8112)
//
// The older verify/ui.mjs drives the alert inbox, which this UI generation no
// longer has, so the new cards get their own harness.

import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const APP = process.argv[2] ?? "http://localhost:8112";

const BROWSERS = [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
];

const failures = [];
const results = {};

function check(name, ok, detail) {
  results[name] = { ok, detail };
  if (!ok) failures.push(`${name}: ${detail}`);
}

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function waitFor(fn, timeout = 15000, step = 150) {
  const started = Date.now();
  for (;;) {
    const value = await fn();
    if (value) return value;
    if (Date.now() - started > timeout) return null;
    await sleep(step);
  }
}

async function openTarget(port, url) {
  const response = await fetch(
    `http://127.0.0.1:${port}/json/new?${encodeURIComponent(url)}`,
    { method: "PUT" }
  );
  return response.json();
}

async function session(wsUrl) {
  const ws = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = reject;
  });

  let id = 0;
  const pending = new Map();

  ws.onmessage = event => {
    const message = JSON.parse(event.data);
    const slot = pending.get(message.id);
    if (!slot) return;
    pending.delete(message.id);
    if (message.error) slot.reject(new Error(message.error.message));
    else slot.resolve(message.result);
  };

  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const current = ++id;
      pending.set(current, { resolve, reject });
      ws.send(JSON.stringify({ id: current, method, params }));
    });

  return {
    evaluate: async expression => {
      const result = await send("Runtime.evaluate", {
        expression,
        awaitPromise: true,
        returnByValue: true
      });
      if (result.exceptionDetails) {
        throw new Error(result.exceptionDetails.text ?? "evaluate failed");
      }
      return result.result.value;
    },
    close: () => ws.close()
  };
}

const browser = BROWSERS.find(path => existsSync(path));
if (!browser) {
  console.error("No Chrome or Edge found");
  process.exit(1);
}

const profile = mkdtempSync(join(tmpdir(), "dg-upgrade-ui-"));
const child = spawn(browser, [
  "--headless=new",
  "--remote-debugging-port=0",
  `--user-data-dir=${profile}`,
  "--no-first-run",
  "--no-default-browser-check",
  "--disable-gpu",
  "about:blank"
], { stdio: "ignore" });

let page;

try {
  const portFile = join(profile, "DevToolsActivePort");

  const port = await waitFor(() => {
    if (!existsSync(portFile)) return null;
    const text = readFileSync(portFile, "utf8").trim();
    return text ? Number(text.split("\n")[0]) : null;
  }, 10000, 100);

  if (!port) throw new Error("DevToolsActivePort never appeared");

  const target = await openTarget(port, APP);
  page = await session(target.webSocketDebuggerUrl);

  await page.evaluate("location.href = " + JSON.stringify(APP));

  const card = await waitFor(
    () => page.evaluate(`(() => {
      const el = document.querySelector("#remote");
      return el ? el.textContent : null;
    })()`),
    25000
  );

  check("remote card rendered", card !== null, String(card).slice(0, 80));

  const uplink = await page.evaluate(`(() => {
    const el = document.querySelector("#remote");
    if (!el) return null;
    return {
      labels: [...el.querySelectorAll(".remote-metrics dt")].map(n => n.textContent.trim()),
      empty: /No measured uplink yet/.test(el.textContent || ""),
      declares: /declared by the operator/.test(el.textContent || "")
    };
  })()`);

  check(
    "uplink shows measurements or the empty state",
    uplink !== null && (uplink.labels.length >= 3 || uplink.empty),
    JSON.stringify(uplink)
  );
  check(
    "uplink never claims a link technology",
    uplink !== null && uplink.declares,
    JSON.stringify(uplink)
  );

  const camera = await page.evaluate(`(() => {
    const el = document.querySelector("#remote");
    return {
      empty: /No camera attached/.test(el?.textContent || ""),
      frames: el ? el.querySelectorAll(".remote-frame").length : 0
    };
  })()`);

  check("camera card starts with no frame", camera.frames === 0 || camera.empty, JSON.stringify(camera));

  const floodLoaded = await waitFor(
    () => page.evaluate(`(() => {
      const el = document.querySelector(".c-flood");
      if (!el) return false;
      return !/Forecast not loaded yet/.test(el.textContent || "");
    })()`),
    30000,
    500
  );

  check("flood forecast loads in the page", Boolean(floodLoaded), String(floodLoaded));

  const flood = await page.evaluate(`(() => {
    const el = document.querySelector(".c-flood");
    if (!el) return null;
    return { body: (el.textContent || "").trim().slice(0, 400) };
  })()`);

  check("flood card rendered", flood !== null && flood.body.length > 20, JSON.stringify(flood).slice(0, 120));
  check(
    "flood card states its model or a reason",
    flood !== null &&
      /not a hydrology model|No forecast|Missing site input|No rainfall forecast|No camera/.test(flood.body),
    JSON.stringify(flood).slice(0, 120)
  );

  // A real frame must become visible: no frozen image, no placeholder.
  // A real 1x1 JPEG: a byte blob that merely starts with FFD8FF would be
  // rejected by the image decoder, and the browser would show nothing.
  const jpeg = Buffer.from(
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a" +
    "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAA" +
    "AAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q==",
    "base64"
  );

  const posted = await fetch(`${APP}/api/v1/camera/frame`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      key: process.env.DRAINGUARD_CAMERA_KEY ?? "p8b-cam",
      asset_id: "PUMP-01",
      captured_at: new Date().toISOString(),
      jpeg_b64: jpeg.toString("base64")
    })
  });

  check("a frame can be posted", posted.ok, `status=${posted.status}`);

  const link = await fetch(`${APP}/api/v1/camera/link?asset_id=PUMP-01`).then(r => r.json());
  check("camera link reports throughput", (link.fps ?? 0) > 0, JSON.stringify(link));

  await sleep(6000);

  const frame = await page.evaluate(`(() => {
    const img = document.querySelector(".remote-frame");
    if (!img) return { state: "missing" };
    const box = img.getBoundingClientRect();
    return {
      src: img.getAttribute("src"),
      cls: img.className,
      complete: img.complete,
      natural: img.naturalWidth,
      w: Math.round(box.width),
      h: Math.round(box.height)
    };
  })()`);

  check(
    "the page points the camera image at the frame endpoint",
    Boolean(frame.src && frame.src.includes("/api/v1/camera/latest")),
    JSON.stringify(frame)
  );

  const probe = await page.evaluate(`(async () => {
    const img = document.querySelector(".remote-frame");
    if (!img) return { state: "missing" };
    const url = img.src;
    const response = await fetch(url, { cache: "no-store" });
    const blob = await response.blob();
    return {
      url: url.split("?")[0],
      status: response.status,
      type: response.headers.get("content-type"),
      bytes: blob.size
    };
  })()`);

  check(
    "the same frame URL answers the page",
    probe.status === 200 && String(probe.type).startsWith("image/"),
    JSON.stringify(probe)
  );

  check(
    "the camera image really loaded",
    frame.complete === true && frame.natural > 0,
    JSON.stringify(frame)
  );

  // Bench (live) scenario: the rig owns PUMP-01 and the card says so.
  const scenario = await fetch(
    `${APP}/api/v1/demo/scenario?scenario=bench`,
    { method: "POST" }
  ).then(r => r.json());

  check("bench scenario is accepted", scenario.scenario === "bench", JSON.stringify(scenario));

  const benchSample = {
    message_id: `bench-ui-${Date.now()}`,
    asset_id: "PUMP-01",
    timestamp: new Date().toISOString(),
    source: "bench",
    pump_status: "running",
    sensor_status: "ok",
    discharge_lpm: 55.0
  };

  const benchPost = await fetch(`${APP}/api/v1/telemetry`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-ingest-key": process.env.DRAINGUARD_INGEST_KEY ?? "p8b" },
    body: JSON.stringify(benchSample)
  });

  check("a bench sample is accepted", benchPost.ok, `status=${benchPost.status}`);

  const benchCard = await waitFor(
    () => page.evaluate(`(() => {
      const body = document.body.textContent || "";
      return /bench rig over live serial/.test(body) ? body.slice(0, 0) || true : null;
    })()`),
    20000,
    500
  );

  check("the dashboard marks the bench reading", Boolean(benchCard), String(benchCard));

  // Anomaly detector: 60 steady samples then one outlier must flag.
  const base = Date.now() - 60 * 1000;

  for (let index = 0; index < 60; index += 1) {
    await fetch(`${APP}/api/v1/telemetry`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-ingest-key": process.env.DRAINGUARD_INGEST_KEY ?? "p8b" },
      body: JSON.stringify({
        message_id: `anom-${index}-${base}`,
        asset_id: "PUMP-02",
        timestamp: new Date(base + index * 1000).toISOString(),
        source: "synthetic",
        simulation_profile: "flow-demo-v1",
        pump_status: "running",
        sensor_status: "ok",
        water_level_m: 1.2,
        speed_pct: 80.0,
        static_head_m: 6.0,
        discharge_lpm: 92.0 + (index % 3),
        inflow_lpm: 60.0,
        power_kw: 0.2,
        current_a: 1.1
      })
    });
  }

  await fetch(`${APP}/api/v1/telemetry`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-ingest-key": process.env.DRAINGUARD_INGEST_KEY ?? "p8b" },
    body: JSON.stringify({
      message_id: `anom-outlier-${base}`,
      asset_id: "PUMP-02",
      timestamp: new Date().toISOString(),
      source: "synthetic",
      simulation_profile: "flow-demo-v1",
      pump_status: "running",
      sensor_status: "ok",
      water_level_m: 1.2,
      speed_pct: 80.0,
      static_head_m: 6.0,
      discharge_lpm: 92.0,
      inflow_lpm: 60.0,
      power_kw: 3.2,
      current_a: 9.5
    })
  });

  const anomaly = await waitFor(
    async () => {
      const body = await fetch(`${APP}/api/v1/snapshot`).then(r => r.json());
      const asset = (body.assets ?? []).find(item => item.asset_id === "PUMP-02");
      return asset && asset.unusual && asset.unusual.flagged ? asset.unusual : null;
    },
    20000,
    1000
  );

  check(
    "the anomaly detector flags the outlier",
    Boolean(anomaly) && (anomaly.drivers ?? []).includes("power_per_flow"),
    JSON.stringify(anomaly)
  );

  const floodApi = await fetch(`${APP}/api/v1/flood/forecast`).then(r => r.json());
  check(
    "flood API returns a balance or a named reason",
    Boolean(floodApi.balance && (floodApi.balance.error || "inflow_lpm" in floodApi.balance)),
    Object.keys(floodApi.balance ?? {}).join(",")
  );
} finally {
  page?.close();
  child.kill();
  await sleep(400);
  try {
    rmSync(profile, { recursive: true, force: true, maxRetries: 3 });
  } catch {
    // Chrome can still hold the temp profile; the OS reclaims it.
  }
}

console.log(JSON.stringify(results, null, 2));

if (failures.length) {
  console.error(`FAILED ${failures.length}`);
  for (const failure of failures) console.error(" - " + failure);
  process.exit(1);
}

console.log("PASS");

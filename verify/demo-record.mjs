// Records a scripted screencast of the dashboard and writes frames + captions.
// Usage: node verify/demo-record.mjs <app-url> <out-dir>

import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const APP = process.argv[2] ?? "http://localhost:8114";
const OUT = process.argv[3] ?? "demo-frames";

const BROWSERS = [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
];

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function waitFor(fn, timeout = 20000, step = 150) {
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

async function session(wsUrl, onEvent) {
  const ws = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = reject;
  });

  let id = 0;
  const pending = new Map();

  ws.onmessage = event => {
    const message = JSON.parse(event.data);
    if (message.method) {
      onEvent?.(message);
      return;
    }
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
    send,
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

mkdirSync(OUT, { recursive: true });

const profile = mkdtempSync(join(tmpdir(), "dg-demo-"));
const child = spawn(browser, [
  "--headless=new",
  "--hide-scrollbars",
  "--remote-debugging-port=0",
  `--user-data-dir=${profile}`,
  "--no-first-run",
  "--no-default-browser-check",
  "--disable-gpu",
  "--window-size=1280,800",
  "about:blank"
], { stdio: "ignore" });

const frames = [];
const captions = [];
let page;
let startedAt = 0;

try {
  const portFile = join(profile, "DevToolsActivePort");
  const port = await waitFor(() => {
    if (!existsSync(portFile)) return null;
    const text = readFileSync(portFile, "utf8").trim();
    return text ? Number(text.split("\n")[0]) : null;
  }, 10000, 100);

  if (!port) throw new Error("DevToolsActivePort never appeared");

  const target = await openTarget(port, APP);
  page = await session(target.webSocketDebuggerUrl, message => {
    if (message.method !== "Page.screencastFrame") return;
    const { data, sessionId, metadata } = message.params;
    const index = frames.length;
    const name = `frame-${String(index).padStart(5, "0")}.jpg`;
    writeFileSync(join(OUT, name), Buffer.from(data, "base64"));
    frames.push({
      file: name,
      at: Date.now() - startedAt,
      width: metadata.deviceWidth,
      height: metadata.deviceHeight
    });
    page.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
  });

  await page.send("Emulation.setDeviceMetricsOverride", {
    width: 1280,
    height: 800,
    deviceScaleFactor: 1,
    mobile: false
  });

  await page.evaluate("location.href = " + JSON.stringify(APP));

  await waitFor(
    () => page.evaluate("Boolean(document.querySelector('.side-nav'))"),
    25000
  );

  await page.send("Page.startScreencast", {
    format: "jpeg",
    quality: 82,
    maxWidth: 1280,
    maxHeight: 800,
    everyNthFrame: 1
  });

  startedAt = Date.now();

  let base = 0;

  const at = async seconds => {
    const wait = (base + seconds) * 1000 - (Date.now() - startedAt);
    if (wait > 0) await sleep(wait);
  };

  const scrollTo = selector =>
    page.evaluate(`(() => {
      const el = document.querySelector(${JSON.stringify(selector)});
      if (!el) return false;
      el.scrollIntoView({ behavior: "smooth", block: "center" });
      return true;
    })()`);

  const dismiss = () =>
    page.evaluate(`(() => {
      const button = [...document.querySelectorAll("button")]
        .find(node => /dismiss notification/i.test(node.textContent || ""));
      if (button) { button.click(); return true; }
      return false;
    })()`);

  const top = () =>
    page.evaluate(`(() => { window.scrollTo({ top: 0, behavior: "smooth" }); return true; })()`);

  const mark = (from, text) => captions.push({ from: base + from, text });

  mark(0, "DrainGuard - predictive drainage intelligence");

  // The intro gate needs a hydrated page before a synthetic click lands.
  for (let attempt = 0; attempt < 60; attempt += 1) {
    const state = await page.evaluate(`(() => {
      const button = [...document.querySelectorAll("button")]
        .find(node => /enter dashboard/i.test(node.textContent || ""));
      if (button) { button.click(); return "clicked"; }
      return document.querySelector(".side-nav") ? "in" : "waiting";
    })()`);
    if (state === "in") break;
    await sleep(500);
  }

  base = (Date.now() - startedAt) / 1000;

  await at(5);
  mark(5, "Live pump status: severity band, flow and deficit");
  await scrollTo(".c-deficit");
  await at(9.5);

  mark(9.5, "Each pump has its own card and history");
  await dismiss();
  await page.evaluate(`(() => {
    const button = document.querySelector('[data-asset-id="PUMP-02"]');
    if (button) button.click();
    return Boolean(button);
  })()`);
  await at(13);

  mark(13, "Detection lead time: 20 s before the 40% breach");
  await scrollTo(".c-advisory, #advisory");
  await dismiss();
  await at(18);

  mark(18, "Unusual-pattern detector: IsolationForest, observation only");
  await at(22);

  mark(22, "Rain-driven overflow forecast from live weather data");
  await scrollTo(".c-flood");
  await at(26.5);

  mark(26.5, "Remote inspection: measured uplink and a live camera frame");
  await scrollTo("#remote");
  await dismiss();
  await at(31);

  mark(31, "The assistant answers from the live state, with follow-ups");
  await scrollTo(".c-assistant");
  await at(32.5);

  await page.evaluate(`(() => {
    const input = document.querySelector("#chat-input");
    if (!input) return false;
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype, "value"
    ).set;
    setter.call(input, "Which pump needs attention first?");
    input.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  })()`);
  await at(33.5);

  await page.evaluate(`(() => {
    const form = document.querySelector(".chat-form");
    if (!form) return false;
    form.requestSubmit();
    return true;
  })()`);
  await at(42);

  mark(42, "Advisory only - nothing here commands a pump");
  await top();
  await at(46);

  await page.send("Page.stopScreencast").catch(() => {});
} finally {
  page?.close();
  child.kill();
  await sleep(400);
  try {
    rmSync(profile, { recursive: true, force: true, maxRetries: 3 });
  } catch {
    // Chrome can hold the profile briefly; the OS reclaims it.
  }
}

writeFileSync(
  join(OUT, "captions.json"),
  JSON.stringify({ captions, frames }, null, 2)
);

const last = frames.length ? frames[frames.length - 1].at : 0;
console.log(JSON.stringify({ frames: frames.length, seconds: Math.round(last / 1000) }));

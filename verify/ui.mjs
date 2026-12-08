// Drives the real dashboard against the real API and asserts the inbox works.
// Usage: node verify/ui.mjs [app-url]

import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const APP = process.argv[2] ?? "http://127.0.0.1:8112";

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

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

async function waitFor(fn, timeout = 15000, step = 100) {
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
    message.error ? slot.reject(new Error(message.error.message)) : slot.resolve(message.result);
  };

  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const message = { id: ++id, method, params };
      pending.set(message.id, { resolve, reject });
      ws.send(JSON.stringify(message));
    });

  await send("Runtime.enable");

  const evaluate = async expression => {
    const result = await send("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true
    });
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.text);
    }
    return result.result.value;
  };

  return { evaluate, close: () => ws.close() };
}

const browser = BROWSERS.find(path => existsSync(path));

if (!browser) {
  console.error("No Chrome or Edge found");
  process.exit(2);
}

const profile = mkdtempSync(join(tmpdir(), "dg-ui-"));

const child = spawn(
  browser,
  [
    "--headless=new",
    "--remote-debugging-port=0",
    `--user-data-dir=${profile}`,
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-gpu",
    "about:blank"
  ],
  { stdio: "ignore" }
);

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

  const nav = await waitFor(
    () => page.evaluate(`(() => {
      const links = [...document.querySelectorAll(".side-nav .side-link")];
      return links.length ? links.map(b => b.getAttribute("aria-label")) : null;
    })()`)
  );

  check(
    "sidebar lists the inbox",
    nav.some(label => label && label.startsWith("Inbox")),
    JSON.stringify(nav)
  );

  const pill = await waitFor(
    () => page.evaluate(`(() => {
      const el = document.querySelector(".side-nav .nav-count");
      return el ? el.textContent.trim() : "";
    })()`)
  );

  check("unread pill shows a count", pill !== null && pill !== "", `pill=${pill}`);

  await page.evaluate(`(() => {
    const inbox = [...document.querySelectorAll(".side-nav .side-link")]
      .find(b => b.getAttribute("title") === "Inbox");
    inbox.click();
    return true;
  })()`);

  const firstRow = await waitFor(
    () => page.evaluate(`(() => {
      const row = document.querySelector(".alert-row");
      return row ? row.innerText.replace(/\\s+/g, " ").trim() : null;
    })()`),
    20000
  );

  check("alert row renders", Boolean(firstRow), String(firstRow));
  check("row names the machine", /PUMP-0\d/.test(firstRow ?? ""), String(firstRow));
  check(
    "row names the condition",
    /equipment degraded|equipment failure|sensor fault|pump stopped|energy anomaly|telemetry stale/i.test(firstRow ?? ""),
    String(firstRow)
  );
  check(
    "row shows the deficit or says there is none",
    /\d+\.\d%|no deficit/.test(firstRow ?? ""),
    String(firstRow)
  );
  check(
    "row shows an email outcome",
    /email (sent|queued|skipped|suppressed|failed)/i.test(firstRow ?? ""),
    String(firstRow)
  );

  const acked = await page.evaluate(`(() => {
    const button = document.querySelector(".alert-ack");
    if (!button) return "no-button";
    button.click();
    return "clicked";
  })()`);

  const ackSettled = await waitFor(
    () => page.evaluate(`(() => {
      const done = document.querySelector(".alert-acked");
      return done ? done.textContent.trim() : null;
    })()`),
    10000
  );

  check("acknowledge settles in place", acked === "clicked" && Boolean(ackSettled), String(ackSettled));

  await page.evaluate(`(() => {
    const assistant = [...document.querySelectorAll(".side-nav .side-link")]
      .find(b => b.getAttribute("title") === "Assistant");
    assistant.click();
    return true;
  })()`);

  const chips = await waitFor(
    () => page.evaluate("document.querySelectorAll('.chat-chip').length")
  );

  check("assistant offers example questions", chips === 3, `chips=${chips}`);

  await page.evaluate(`(() => {
    document.querySelector(".chat-chip").click();
    return true;
  })()`);

  const composer = await waitFor(
    () => page.evaluate(
      "document.querySelector('.chat-composer textarea').value"
    )
  );

  check("a chip fills the composer", Boolean(composer), String(composer));

  await page.evaluate(`(() => {
    document.querySelector(".chat-composer button").click();
    return true;
  })()`);

  const reply = await waitFor(
    () => page.evaluate(`(() => {
      const turns = document.querySelectorAll(".chat-turn");
      if (!turns.length) return null;
      const text = turns[turns.length - 1].innerText
        .replace(/\\s+/g, " ").trim();
      return text.length > 30 ? text : null;
    })()`),
    60000
  );

  check(
    "assistant answers from the dashboard",
    Boolean(reply),
    String(reply).slice(0, 160)
  );

  const injected = await page.evaluate(
    "document.querySelectorAll('.chat-log img, .chat-log script, .chat-log b').length"
  );

  check("reply renders as text only", injected === 0, `nodes=${injected}`);

  await page.evaluate(`(() => {
    const settings = [...document.querySelectorAll(".side-nav .side-link")]
      .find(b => b.getAttribute("title") === "Settings");
    settings.click();
    return true;
  })()`);

  const form = await waitFor(
    () => page.evaluate(`(() => {
      const input = document.querySelector('input[name="alert_email"]');
      return input ? { type: input.type, required: input.required } : null;
    })()`)
  );

  check(
    "recipient field is an email input",
    form && form.type === "email" && form.required,
    JSON.stringify(form)
  );

  await page.evaluate(`(() => {
    const input = document.querySelector('input[name="alert_email"]');
    const setter = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype, "value"
    ).set;
    setter.call(input, "qa@example.com");
    input.dispatchEvent(new Event("input", { bubbles: true }));
    document.querySelector(".alert-form button[type=submit]").click();
    return true;
  })()`);

  const notice = await waitFor(
    () => page.evaluate(`(() => {
      const notes = [...document.querySelectorAll('.card-note[role="status"]')];
      return notes.map(n => n.textContent.trim()).find(Boolean) ?? null;
    })()`),
    10000
  );

  check("save confirms in the UI", /saved/i.test(notice ?? ""), String(notice));

  const persisted = await fetch(`${APP}/api/v1/settings`).then(r => r.json());

  check(
    "recipient persisted on the server",
    persisted.alert_email === "qa@example.com",
    JSON.stringify(persisted)
  );

  const smtpNote = await page.evaluate(`(() => {
    const notes = [...document.querySelectorAll(".card-note")]
      .map(n => n.textContent);
    return notes.some(n => /SMTP is not configured/.test(n));
  })()`);

  const settings = await fetch(`${APP}/api/v1/settings`).then(r => r.json());

  check(
    "the SMTP note matches the server state",
    smtpNote === !settings.smtp_configured,
    `note=${smtpNote} configured=${settings.smtp_configured}`
  );
} finally {
  page?.close();
  child.kill();
  await sleep(500);
  try {
    rmSync(profile, { recursive: true, force: true, maxRetries: 3 });
  } catch {
    // Chrome can still hold a temp profile handle; the OS reclaims it.
  }
}

console.log(JSON.stringify(results, null, 2));

if (failures.length) {
  console.error(`FAILED ${failures.length}`);
  for (const failure of failures) console.error(" - " + failure);
  process.exit(1);
}

console.log("PASS");

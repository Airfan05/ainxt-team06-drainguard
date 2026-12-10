import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, isAbsolute, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const WORKSPACE = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const APP = process.argv[2] ?? "http://127.0.0.1:3000";
const SHOT = process.argv[3] ? resolve(WORKSPACE, process.argv[3]) : null;
const BROWSERS = [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
];
const results = {};
const failures = [];
let child;
let page;
let profile;
let blocked = false;

function check(name, ok, detail) {
  results[name] = { ok: Boolean(ok), detail };
  if (!ok) failures.push(`${name}: ${detail}`);
}
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
async function waitFor(fn, timeout = 15000) {
  const deadline = Date.now() + timeout;
  do {
    const value = await fn();
    if (value) return value;
    await delay(100);
  } while (Date.now() < deadline);
  return null;
}

async function openTarget(port) {
  const response = await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {
    method: "PUT", signal: AbortSignal.timeout(10000)
  });
  if (!response.ok) throw Error(`CDP target ${response.status}`);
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
    clearTimeout(slot.timer);
    message.error ? slot.reject(Error(message.error.message)) : slot.resolve(message.result);
  };
  ws.onclose = () => {
    for (const slot of pending.values()) {
      clearTimeout(slot.timer);
      slot.reject(Error("CDP session closed"));
    }
    pending.clear();
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const message = { id: ++id, method, params };
    const timer = setTimeout(() => {
      pending.delete(message.id);
      reject(Error(`CDP timeout: ${method}`));
    }, 20000);
    pending.set(message.id, { resolve, reject, timer });
    ws.send(JSON.stringify(message));
  });
  await send("Runtime.enable");
  await send("Page.enable");
  const evaluate = async expression => {
    const result = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text);
    return result.result.value;
  };
  return { send, evaluate, close: () => ws.close() };
}
async function click(selector) {
  return page.evaluate(`(() => {
    const button = [...document.querySelectorAll(${JSON.stringify(selector)})]
      .find(element => element.getClientRects().length > 0 && !element.disabled);
    if (!button) return false;
    button.click();
    return true;
  })()`);
}
async function clickText(text) {
  return page.evaluate(`(() => {
    const button = [...document.querySelectorAll('button')]
      .find(element => element.textContent.trim() === ${JSON.stringify(text)} && element.getClientRects().length > 0 && !element.disabled);
    if (!button) return false;
    button.click();
    return true;
  })()`);
}
async function screenshot() {
  if (!SHOT || !page) return;
  const image = await page.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  writeFileSync(SHOT, Buffer.from(image.data, "base64"));
  results.screenshot = { ok: true, detail: SHOT };
}
async function settled() {
  return page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))");
}

try {
  if (SHOT) {
    const path = relative(WORKSPACE, SHOT);
    if (isAbsolute(path) || path === ".." || path.startsWith("../") || path.startsWith("..\\") || !SHOT.toLowerCase().endsWith(".png")) {
      throw Error("Screenshot must be a PNG path inside the workspace");
    }
    if (!existsSync(dirname(SHOT))) throw Error("Screenshot parent directory must already exist");
  }
  const browser = BROWSERS.find(existsSync);
  if (!browser) throw Error("No installed Chrome or Edge found");
  let snapshot;
  try {
    const response = await fetch(`${APP}/api/v1/snapshot`, { signal: AbortSignal.timeout(10000) });
    if (!response.ok) throw Error(`snapshot HTTP ${response.status}`);
    snapshot = await response.json();
  } catch (error) {
    blocked = true;
    throw Error(`Runtime unavailable: ${error.message}`);
  }
  const primary = snapshot.assets?.find(asset => asset.asset_id === "PUMP-01" && asset.simulation_profile === "flow-demo-v1" && asset.status === "critical" && !asset.stale);
  const support = snapshot.backup_support;
  if (!primary || !support?.active || !support.simulated || support.primary_asset_id !== "PUMP-01" || support.backup_asset_id !== "PUMP-03") {
    blocked = true;
    throw Error("Caller must provide fresh PUMP-01 critical flow-demo-v1 data and confirmed active simulated PUMP-03 support");
  }

  if (!existsSync(WORKSPACE)) throw Error("Workspace does not exist");
  const profileParent = join(WORKSPACE, ".workbuddy-ai", "local");
  mkdirSync(profileParent, { recursive: true });
  profile = mkdtempSync(join(profileParent, "flow-ui-browser-"));
  child = spawn(browser, ["--headless=new", "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--no-default-browser-check", "--disable-gpu", "about:blank"], { stdio: "ignore" });
  let launchError;
  child.on("error", error => { launchError = error; });
  const port = await waitFor(() => {
    if (launchError) throw launchError;
    const path = join(profile, "DevToolsActivePort");
    return existsSync(path) ? Number(readFileSync(path, "utf8").split("\n")[0]) : null;
  }, 10000);
  if (!port) throw Error("DevToolsActivePort never appeared");
  const target = await openTarget(port);
  page = await session(target.webSocketDebuggerUrl);
  await page.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  await page.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
  await page.send("Page.navigate", { url: APP });
  const ready = await waitFor(() => page.evaluate("Boolean(document.querySelector('button') && document.querySelector('main'))"), 30000);
  if (!ready) throw Error("Dashboard did not render");
  const hydrated = await waitFor(() => page.evaluate("Boolean(document.querySelector('[data-flow-banner=\"PUMP-01\"]'))"));
  if (!hydrated) throw Error("Current critical state did not load after hydration");
  if (await page.evaluate("Boolean(document.querySelector('[aria-label=\"Welcome to DrainGuard\"]'))")) {
    if (!await click('[aria-label="Welcome to DrainGuard"] .welcome-skip')) throw Error("Welcome entry button is unavailable");
  }
  const entered = await waitFor(() => page.evaluate("!document.querySelector('[aria-label=\"Welcome to DrainGuard\"]') && !document.querySelector('.app[inert]') && !document.documentElement.dataset.welcome"));
  if (!entered) throw Error("Welcome cover did not close");
  await settled();
  const banner = await page.evaluate("document.querySelector('[data-flow-banner=\"PUMP-01\"]')?.innerText");
  if (!banner) throw Error("Current critical banner did not render");
  await clickText("Pause auto-refresh");

  check("persistent urgent banner", /Immediate repair required/.test(banner) && /Critical.*PUMP-01/.test(banner), banner);
  check("actual and expected flow", /Primary flow:\s*\d+(?:\.\d+)? L\/min\s*actual \/\s*100 L\/min\s*expected/.test(banner), banner);
  check("actual and expected intensity", /Energy intensity:\s*0\.\d{4} Wh\/L\s*actual \/\s*0\.033 Wh\/L\s*expected/.test(banner), banner);
  check("repair action is explicit", /Arrange immediate inspection and repair of PUMP-01/.test(banner), banner);
  check("asset card displays current critical label", await page.evaluate("document.querySelector('[data-asset-id=\"PUMP-01\"] .asset-status')?.textContent.trim() === 'critical'"), "PUMP-01 asset row");
  check("honest active backup", banner.includes("PUMP-03 backup support active. Simulated support only; no physical pump command sent."), banner);
  const notice = await page.evaluate(`(() => {
    const element = document.querySelector('[data-flow-notice="PUMP-01"][data-stage="critical"]');
    return element ? { role: element.querySelector('p')?.getAttribute('role'), atomic: element.querySelector('p')?.getAttribute('aria-atomic'), modal: element.closest('[aria-modal="true"]') !== null, focusInside: element.contains(document.activeElement) } : null;
  })()`);
  check("nonmodal atomic critical transition", notice?.role === "alert" && notice.atomic === "true" && !notice.modal && !notice.focusInside, JSON.stringify(notice));
  const labels = await page.evaluate("[...document.querySelectorAll('.flow-reference strong')].map(element => element.textContent.trim())");
  check("four severity labels", JSON.stringify(labels) === JSON.stringify(["Healthy", "Minor", "Major", "Critical"]), JSON.stringify(labels));
  const dismissed = await click('[aria-label="Dismiss PUMP-01 critical notification"]');
  await settled();
  check("dismissal leaves urgent banner", dismissed && await page.evaluate("!document.querySelector('[data-flow-notice=\"PUMP-01\"][data-stage=\"critical\"]') && Boolean(document.querySelector('[data-flow-banner=\"PUMP-01\"]'))"), "Dismiss via accessible button; banner stays");

  await click('[data-asset-id="PUMP-02"]');
  await click('[data-asset-id="PUMP-01"]');
  const focusBefore = await page.evaluate(`(() => {
    const target = document.querySelector('.side-nav [aria-label="Overview"]');
    target?.focus();
    return { found: Boolean(target), focused: document.activeElement === target, label: document.activeElement?.getAttribute('aria-label'), tag: document.activeElement?.tagName };
  })()`);
  await clickText("Refresh telemetry");
  await waitFor(() => page.evaluate("![...document.querySelectorAll('button')].some(button => button.textContent.trim() === 'Refresh telemetry' && button.disabled)"));
  const focusAfter = await page.evaluate(`({
    popup: Boolean(document.querySelector('[data-flow-notice="PUMP-01"][data-stage="critical"]')),
    label: document.activeElement?.getAttribute('aria-label'),
    tag: document.activeElement?.tagName,
    text: document.activeElement?.textContent?.slice(0, 80)
  })`);
  check("selection and refresh do not reopen or steal focus", focusBefore.focused && !focusAfter.popup && focusAfter.label === "Overview", JSON.stringify({before:focusBefore,after:focusAfter}));

  const fetchLabel = "[...document.querySelectorAll('.page-meta span')].find(element => element.textContent.startsWith('Last fetch '))?.textContent";
  const beforePoll = await page.evaluate(fetchLabel);
  await clickText("Resume auto-refresh");
  const polled = await waitFor(() => page.evaluate(`Boolean(${fetchLabel}) && (${fetchLabel}) !== ${JSON.stringify(beforePoll)}`), 8000);
  await clickText("Pause auto-refresh");
  check("real polling does not reopen the same stage", polled && await page.evaluate("!document.querySelector('[data-flow-notice=\"PUMP-01\"][data-stage=\"critical\"]') && Boolean(document.querySelector('[data-flow-banner=\"PUMP-01\"]'))"), "Resumed real five-second polling, then paused");

  for (const theme of ["light", "dark", "light"]) {
    const clicked = await click(`[aria-label="${theme === "light" ? "Light" : "Dark"} theme"]`);
    await settled();
    const state = await page.evaluate("document.documentElement.dataset.theme");
    check(`theme ${theme} ${Object.keys(results).length}`, clicked && state === theme && await page.evaluate("Boolean(document.querySelector('[data-flow-banner=\"PUMP-01\"]'))"), `theme=${state}`);
  }
  const oldDocument = await page.evaluate("performance.timeOrigin");
  await page.send("Page.reload", { ignoreCache: true });
  const reloaded = await waitFor(() => page.evaluate(`performance.timeOrigin !== ${oldDocument} && document.querySelector('[data-flow-banner="PUMP-01"]') && Boolean(${fetchLabel}) && [...document.querySelectorAll('button')].some(button => button.textContent.trim() === 'Pause auto-refresh')`), 30000);
  if (!reloaded) throw Error("Dashboard did not reload into current critical state");
  await clickText("Pause auto-refresh");
  await settled();
  check("reload does not reopen the same stage", await page.evaluate("!document.querySelector('[data-flow-notice=\"PUMP-01\"][data-stage=\"critical\"]')"), "Session-stage memory survived page reload");
  const delivery = await waitFor(() => page.evaluate("document.querySelector('[data-flow-banner=\"PUMP-01\"] [data-flow-delivery]')?.textContent"));
  check("truthful email status is present", /Email (sent|queued|pending|skipped|suppressed|failed|delivery status unavailable)|No matching current-stage alert/.test(delivery ?? ""), delivery);
  try {
    const response = await fetch(`${APP}/api/v1/alerts`, { signal: AbortSignal.timeout(10000) });
    if (!response.ok) throw Error(`alerts HTTP ${response.status}`);
    const payload = await response.json();
    const latest = [...(payload.alerts ?? [])]
      .sort((a, b) => (Date.parse(b.raised_at) || 0) - (Date.parse(a.raised_at) || 0))
      .find(alert => alert.asset_id === "PUMP-01" && /^flow_(minor|major|critical)$/.test(alert.kind));
    const matches = latest?.kind === "flow_critical" && latest.severity === "critical";
    const status = matches ? latest.email.state : null;
    const known = ["sent", "queued", "pending", "skipped", "suppressed", "failed"].includes(status);
    check("email matches latest current-stage alert", matches
      ? known ? delivery?.startsWith(`Email ${status}`) : delivery?.includes("delivery status unavailable")
      : delivery?.startsWith("No matching current-stage alert"), `latest current-stage email status=${status ?? "unconfirmed"}; UI=${delivery}`);
  } catch (error) {
    results["email API comparison"] = { ok: null, detail: `Could not compare a separate real API read: ${error.message}` };
  }

  await page.send("Emulation.setDeviceMetricsOverride", { width: 375, height: 900, deviceScaleFactor: 1, mobile: true });
  await click('[aria-label="Collapse sidebar"]');
  await settled();
  const narrow = await page.evaluate(`(() => {
    const label = document.querySelector('[data-asset-id="PUMP-01"] .asset-status');
    const dismissTargets = [...document.querySelectorAll('.btn, .theme-option, .collapse-btn, .side-link, select')].filter(element => element.getClientRects().length > 0);
    return { width: document.documentElement.clientWidth, scroll: document.documentElement.scrollWidth, labelVisible: Boolean(label?.getClientRects().length), shortControls: dismissTargets.filter(element => element.getBoundingClientRect().height < 43.5).map(element => element.getAttribute('aria-label') ?? element.textContent.trim()) };
  })()`);
  check("375px has no horizontal overflow", narrow.width === 375 && narrow.scroll <= narrow.width + 1, JSON.stringify(narrow));
  check("mobile critical label remains visible", narrow.labelVisible, JSON.stringify(narrow));
  check("visible controls are at least 44px", narrow.shortControls.length === 0, JSON.stringify(narrow.shortControls));
  check("reduced motion leaves urgent evidence visible", await page.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches && getComputedStyle(document.querySelector('[data-flow-banner=\"PUMP-01\"]')).display !== 'none'"), "Browser emulation uses reduced motion");
  await page.evaluate("window.scrollTo(0, 0)");
  await settled();
  await screenshot();
} catch (error) {
  failures.push(error.message);
  results[blocked ? "blocked" : "driver error"] = { ok: false, detail: error.message };
  try { await screenshot(); } catch (captureError) { results.screenshot = { ok: false, detail: captureError.message }; }
} finally {
  if (page) {
    try { await page.send("Browser.close"); } catch {}
    page.close();
  }
  if (child && child.exitCode === null && child.signalCode === null) {
    await Promise.race([new Promise(resolve => child.once("exit", resolve)), delay(2000)]);
    if (child.exitCode === null && child.signalCode === null) child.kill();
  }
}
if (profile) results["preserved browser profile"] = { ok: true, detail: profile };
console.log(JSON.stringify(results, null, 2));
if (failures.length) {
  console.error(`${blocked ? "BLOCKED" : "ISSUES"}: ${failures.join("; ")}`);
  process.exitCode = blocked ? 2 : 1;
} else {
  console.log("PASS");
}

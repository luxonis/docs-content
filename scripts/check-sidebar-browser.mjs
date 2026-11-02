#!/usr/bin/env node
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";

// Uses the existing Chrome installation and Node's WebSocket; no browser package.
const base = new URL(process.argv[2] ?? "http://127.0.0.1:3017/hardware/");
const canonical = JSON.parse(await readFile("dist/content-bundle/navigation.json", "utf8"));
const expected = new Set();
function collect(children) {
  for (const node of Object.values(children)) {
    if (node.link.hidden) continue;
    if (node.hasPage) expected.add(node.link.path);
    collect(node.navigation);
  }
}
collect(canonical.hardware.sidebarNavigation);
const chrome =
  process.env.CHROME_BIN ?? ["/usr/bin/google-chrome", "/usr/bin/chromium"].find(existsSync);
assert.ok(chrome, "Install Chrome or set CHROME_BIN to run the rendered navigation check");
const profile = await mkdtemp(path.join(tmpdir(), "docs-sidebar-"));
const browser = spawn(
  chrome,
  [
    "--headless",
    "--no-sandbox",
    "--disable-gpu",
    "--remote-debugging-port=0",
    `--user-data-dir=${profile}`,
    "about:blank",
  ],
  { stdio: "ignore" },
);
let ws;
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(check) {
  for (let i = 0; i < 100; i++) {
    if (await check()) return;
    await delay(100);
  }
  throw new Error("Timed out waiting for the documentation browser");
}

try {
  const portFile = path.join(profile, "DevToolsActivePort");
  await until(() => existsSync(portFile));
  const port = (await readFile(portFile, "utf8")).split("\n")[0];
  const tabs = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const page = tabs.find((tab) => tab.type === "page");
  assert.ok(page, "Chrome did not create a documentation test tab");
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = reject;
  });
  const pending = new Map();
  let id = 0;
  ws.onmessage = ({ data }) => {
    const reply = JSON.parse(data);
    const request = pending.get(reply.id);
    if (!request) return;
    pending.delete(reply.id);
    if (reply.error) request.reject(new Error(JSON.stringify(reply.error)));
    else request.resolve(reply.result);
  };
  const call = (method, params = {}) =>
    new Promise((resolve, reject) => {
      pending.set(++id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });
  const evaluate = async (expression) => {
    const result = await call("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    assert.ok(!result.exceptionDetails, JSON.stringify(result.exceptionDetails));
    return result.result.value;
  };
  const visit = async (pathname) => {
    await call("Page.navigate", { url: new URL(pathname, base).href });
    await until(() =>
      evaluate(
        `document.readyState === 'complete' && location.pathname === ${JSON.stringify(pathname)} && !!window.__fullNavigation`,
      ),
    );
  };
  const sidebar = `([...document.querySelectorAll('[role="navigation"][aria-label="Documentation"]')].find(el => el.getClientRects().length))`;
  await call("Page.enable");
  await call("Emulation.setDeviceMetricsOverride", {
    width: 1440,
    height: 1000,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await visit(base.pathname);
  // Expand the actual rendered controls, then compare links rather than metadata.
  for (let i = 0; i < 20; i++) {
    const opened = await evaluate(
      `(() => { const buttons = [...${sidebar}.querySelectorAll('button[aria-expanded="false"]')]; buttons.forEach(b => b.click()); return buttons.length; })()`,
    );
    if (!opened) break;
    await delay(100);
  }
  const links = await evaluate(
    `[...${sidebar}.querySelectorAll('a[href]')].map(a => a.pathname + a.hash)`,
  );
  for (const href of expected)
    assert.ok(links.includes(href), `Missing rendered sidebar link: ${href}`);
  await visit("/software-v3/");
  assert.ok(
    await evaluate(
      `!!${sidebar} && ![...${sidebar}.querySelectorAll('button')].some(b => b.textContent === 'OAK (RVC2)')`,
    ),
    "Sections without an override must keep their original sidebar",
  );
  for (const [pathname, group] of [
    ["/hardware/platform/deploy/oak4-ffc-getting-started/", "Modular FFC cameras"],
    ["/hardware/platform/depth/manual-calibration/", "Calibration"],
    ["/hardware/platform/deploy/usb-deployment-guide/", "OAK (RVC2)"],
  ]) {
    await visit(pathname);
    await until(() =>
      evaluate(
        `[...${sidebar}.querySelectorAll('button')].some(b => b.textContent === ${JSON.stringify(group)} && b.getAttribute('aria-expanded') === 'true')`,
      ),
    );
  }
  await call("Emulation.setDeviceMetricsOverride", {
    width: 390,
    height: 844,
    deviceScaleFactor: 1,
    mobile: true,
  });
  await evaluate(
    `[...document.querySelectorAll('button')].find(b => b.textContent === 'Switch to navigation').click()`,
  );
  await until(() => evaluate(`!!${sidebar}`));
  assert.ok(
    await evaluate(
      `[...${sidebar}.querySelectorAll('a')].some(a => a.pathname === '/hardware/platform/deploy/usb-deployment-guide/')`,
    ),
    "Mobile navigation lost the current page",
  );
  assert.ok(
    await evaluate("document.documentElement.scrollWidth <= window.innerWidth"),
    "Mobile navigation overflows",
  );
  console.log(
    `Rendered sidebar check passed: ${expected.size} links, direct URLs and mobile navigation.`,
  );
} finally {
  ws?.close();
  browser.kill();
  await new Promise((resolve) =>
    browser.exitCode !== null ? resolve() : browser.once("exit", resolve),
  );
  await rm(profile, { recursive: true, force: true, maxRetries: 3 });
}

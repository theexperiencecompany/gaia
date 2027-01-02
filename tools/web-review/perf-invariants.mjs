#!/usr/bin/env node
/**
 * Deterministic runtime performance & mount-stability invariants for the web app.
 *
 * Unlike flaky wall-clock latency assertions, every check here verifies an exact
 * behavioral invariant or deterministic CDP resource/work proxy against a real
 * headless Chromium + standalone Next.js server + live sim API.
 *
 * Every numeric ceiling is loaded from scripts/ci/lib/web_perf_budgets.py, which
 * scripts/ci/baselines.py (baseline-growth) ratchets so thresholds cannot be
 * raised without explicit founder approval.
 *
 * Usage:
 *   node tools/web-review/perf-invariants.mjs --base http://localhost:3212 --api http://localhost:18400
 */
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { loadWebPerfBudgets } from "../../scripts/ci/load-web-perf-budgets.mjs";

const require = createRequire(resolve(import.meta.dirname, "browser.mjs"));
const { chromium } = require("playwright");

const { runtimeBudgets: BUDGETS } = loadWebPerfBudgets();

const argv = process.argv.slice(2);
const arg = (name, fallback) =>
  argv.includes(`--${name}`) ? argv[argv.indexOf(`--${name}`) + 1] : fallback;

const BASE_URL = arg("base", "http://localhost:3212");
const API_URL = arg("api", "http://localhost:18400");
const CHANNEL = process.env.PERF_BROWSER_CHANNEL || undefined;

const failures = [];
function assert(condition, message) {
  if (condition) {
    console.log(`  PASS  ${message}`);
  } else {
    console.error(`  FAIL  ${message}`);
    failures.push(message);
  }
}

function metricValue(metricsResponse, name) {
  return metricsResponse.metrics.find((m) => m.name === name)?.value ?? 0;
}

async function seedTwoConversations() {
  const ids = [];
  for (let i = 1; i <= 2; i += 1) {
    const convoId = crypto.randomUUID();
    const res = await fetch(`${API_URL}/api/v1/conversations/${convoId}/messages`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        message_id: crypto.randomUUID(),
        text: `Perf invariant seed ${i} [[say:Seeded reply ${i} for invariant check.]]`,
      }),
    });
    if (!res.ok) {
      throw new Error(`Failed to seed conversation ${i}: HTTP ${res.status}`);
    }
    ids.push(convoId);
  }
  // Give the sim LLM stub a brief beat to finish writing the assistant reply items.
  await new Promise((r) => setTimeout(r, 1200));
  return ids;
}

function findDuplicateUrls(urls) {
  const counts = new Map();
  for (const u of urls) counts.set(u, (counts.get(u) ?? 0) + 1);
  return [...counts.entries()].filter(([, c]) => c > 1);
}

async function main() {
  console.log(`[perf-invariants] base=${BASE_URL} api=${API_URL}`);
  const [conv1, conv2] = await seedTwoConversations();

  const browser = await chromium.launch({
    headless: true,
    ...(CHANNEL ? { channel: CHANNEL } : {}),
  });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
  });

  // Instrument localStorage.setItem call count and bypass onboarding overlays.
  await context.addInitScript(() => {
    localStorage.setItem("gaia_onboarding_completed", "true");
    localStorage.setItem("gaia_whatsapp_prompt_dismissed", "true");
    const origSetItem = Storage.prototype.setItem;
    window.__lsWrites = 0;
    Storage.prototype.setItem = function patchedSetItem(key, value) {
      if (this === window.localStorage) window.__lsWrites += 1;
      return origSetItem.call(this, key, value);
    };
  });

  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send("Performance.enable");

  const pageErrors = [];
  page.on("pageerror", (err) => pageErrors.push(String(err)));

  // 1. Cold load /c: zero duplicate GET /api/* calls + bounded DOM nodes & JS heap
  const coldGets = [];
  const onColdReq = (req) => {
    if (req.method() !== "GET") return;
    const url = req.url();
    if (url.includes("/api/v1/") || url.includes("/api/releases")) {
      coldGets.push(url.replace(/^https?:\/\/[^/]+/, ""));
    }
  };
  page.on("request", onColdReq);
  await page.goto(`${BASE_URL}/c`, { waitUntil: "networkidle", timeout: 45000 });
  await page.waitForSelector("textarea", { timeout: 15000 });
  await page.waitForTimeout(800);
  page.off("request", onColdReq);

  const coldDupes = findDuplicateUrls(coldGets);
  assert(
    coldDupes.length <= BUDGETS.cold_c_duplicate_api_calls_max,
    `Cold /c has <= ${BUDGETS.cold_c_duplicate_api_calls_max} duplicate GET API calls (${coldGets.length} total${coldDupes.length ? `, dupes: ${JSON.stringify(coldDupes)}` : ""})`,
  );

  // Nodes and heap also count what left the page and was not collected yet, which varies by run.
  await cdp.send("HeapProfiler.collectGarbage");
  const coldMetrics = await cdp.send("Performance.getMetrics");
  const coldDomNodes = Math.round(metricValue(coldMetrics, "Nodes"));
  const coldHeapMB = Math.round((metricValue(coldMetrics, "JSHeapUsedSize") / (1024 * 1024)) * 10) / 10;
  assert(
    coldDomNodes <= BUDGETS.cold_c_dom_nodes_max,
    `Cold /c DOM node count <= ${BUDGETS.cold_c_dom_nodes_max} (actual: ${coldDomNodes})`,
  );
  assert(
    coldHeapMB <= BUDGETS.cold_c_js_heap_mb_max,
    `Cold /c JS heap <= ${BUDGETS.cold_c_js_heap_mb_max} MB (actual: ${coldHeapMB} MB)`,
  );

  // Check visible images on /c are not grossly oversized (catches missing `sizes=`)
  const oversized = await page.evaluate((maxRatio) => {
    const bad = [];
    for (const img of document.querySelectorAll("img")) {
      const rect = img.getBoundingClientRect();
      if (rect.width < 48 || rect.height < 24 || img.naturalWidth === 0) continue;
      if (img.naturalWidth > rect.width * maxRatio) {
        bad.push({
          src: img.currentSrc.slice(0, 120),
          naturalWidth: img.naturalWidth,
          renderedWidth: Math.round(rect.width),
        });
      }
    }
    return bad;
  }, BUDGETS.image_oversize_ratio_max);
  assert(
    oversized.length === 0,
    `No oversized visible images on /c (naturalWidth <= ${BUDGETS.image_oversize_ratio_max}x renderedWidth${oversized.length ? `, found: ${JSON.stringify(oversized)}` : ""})`,
  );

  // 2. Typing invariant on /c: bounded LayoutCount, RecalcStyleCount & localStorage writes
  const ta = page.locator("textarea").first();
  await ta.click();
  await page.evaluate(() => {
    window.__lsWrites = 0;
  });
  const mBeforeType = await cdp.send("Performance.getMetrics");
  const layoutBefore = metricValue(mBeforeType, "LayoutCount");
  const recalcBefore = metricValue(mBeforeType, "RecalcStyleCount");

  await ta.pressSequentially("Testing fast typing!", { delay: 15 });
  await page.waitForTimeout(50);

  const mAfterType = await cdp.send("Performance.getMetrics");
  const typingLayouts = metricValue(mAfterType, "LayoutCount") - layoutBefore;
  const typingRecalcs = metricValue(mAfterType, "RecalcStyleCount") - recalcBefore;
  const lsWritesDuringTyping = await page.evaluate(() => window.__lsWrites);

  assert(
    typingLayouts <= BUDGETS.typing_layouts_max,
    `Typing 20 chars on /c triggers <= ${BUDGETS.typing_layouts_max} layouts (no forced sync reflows; actual: ${typingLayouts})`,
  );
  assert(
    typingRecalcs <= BUDGETS.typing_recalc_styles_max,
    `Typing 20 chars on /c triggers <= ${BUDGETS.typing_recalc_styles_max} style recalcs (actual: ${typingRecalcs})`,
  );
  assert(
    lsWritesDuringTyping <= BUDGETS.typing_ls_writes_max,
    `Typing 20 chars on /c triggers <= ${BUDGETS.typing_ls_writes_max} localStorage writes (actual: ${lsWritesDuringTyping})`,
  );
  await ta.fill("");

  // 3. AppShell & MainSidebar DOM identity across full route cycle + warm nav API check
  await page.evaluate(() => {
    window.__shellMain = document.querySelector("main");
    window.__shellSidebar = document.querySelector('[data-sidebar="sidebar"]');
  });

  // Prime routes once, then measure warm pass
  const cycle = ["/dashboard", "/todos", "/integrations", "/workflows", "/c"];
  for (const route of cycle) {
    await page.locator(`a[href="${route}"]`).first().click();
    await page.waitForURL(new RegExp(`${route}$`), { timeout: 15000 });
    await page.waitForTimeout(350);
  }

  await cdp.send("HeapProfiler.collectGarbage");
  const mBeforeWarmCycle = await cdp.send("Performance.getMetrics");
  const listenersBeforeWarmCycle = metricValue(mBeforeWarmCycle, "JSEventListeners");

  for (const route of cycle) {
    const warmGets = [];
    const onWarmReq = (req) => {
      if (req.method() !== "GET") return;
      const url = req.url();
      if (url.includes("/api/v1/") || url.includes("/api/releases")) {
        warmGets.push(url.replace(/^https?:\/\/[^/]+/, ""));
      }
    };
    page.on("request", onWarmReq);
    await page.locator(`a[href="${route}"]`).first().click();
    await page.waitForURL(new RegExp(`${route}$`), { timeout: 15000 });
    await page.waitForTimeout(350);
    page.off("request", onWarmReq);

    const warmDupes = findDuplicateUrls(warmGets);
    const maxCalls =
      route === "/dashboard" || route === "/todos"
        ? BUDGETS.warm_nav_todo_route_api_calls_max
        : BUDGETS.warm_nav_api_calls_max;
    assert(
      warmDupes.length === 0 && warmGets.length <= maxCalls,
      `Warm nav -> ${route}: 0 dupes and <= ${maxCalls} GET API calls (actual: ${warmGets.length}${warmGets.length ? ` [${warmGets.join(", ")}]` : ""})`,
    );
  }

  await cdp.send("HeapProfiler.collectGarbage");
  const mAfterWarmCycle = await cdp.send("Performance.getMetrics");
  const listenerGrowth = Math.round(
    metricValue(mAfterWarmCycle, "JSEventListeners") - listenersBeforeWarmCycle,
  );
  assert(
    listenerGrowth <= BUDGETS.warm_nav_listener_growth_max,
    `Warm 5-route cycle leaks <= ${BUDGETS.warm_nav_listener_growth_max} JS event listeners (actual delta: ${listenerGrowth})`,
  );

  const shellPreserved = await page.evaluate(() => ({
    mainSame: window.__shellMain !== null && window.__shellMain === document.querySelector("main"),
    sidebarSame:
      window.__shellSidebar !== null &&
      window.__shellSidebar === document.querySelector('[data-sidebar="sidebar"]'),
  }));
  assert(
    shellPreserved.mainSame && shellPreserved.sidebarSame,
    `AppShell (<main>) and MainSidebar never remounted across route navigations (${JSON.stringify(shellPreserved)})`,
  );

  // 4. Warm chat switch invariants: Composer mounted, SSE ?after=, 0 _rsc, bounded layouts/recalcs/long tasks
  await page.locator(`a[href="/c/${conv1}"]`).first().click();
  await page.waitForURL(new RegExp(`/c/${conv1}$`), { timeout: 15000 });
  await page.waitForSelector(".imessage-bubble", { timeout: 15000 });
  await page.waitForTimeout(400);

  await page.evaluate(() => {
    window.__composerTa = document.querySelector("textarea");
  });

  await page.locator(`a[href="/c/${conv2}"]`).first().click();
  await page.waitForURL(new RegExp(`/c/${conv2}$`), { timeout: 15000 });
  await page.waitForTimeout(400);

  const reopenEventUrls = [];
  const reopenRscUrls = [];
  const onEventReq = (req) => {
    const url = req.url();
    if (url.includes(`/api/v1/conversations/${conv1}/events`)) {
      reopenEventUrls.push(url.replace(/^https?:\/\/[^/]+/, ""));
    }
    if (url.includes("_rsc=")) {
      reopenRscUrls.push(url.replace(/^https?:\/\/[^/]+/, ""));
    }
  };
  const mBeforeSwitch = await cdp.send("Performance.getMetrics");
  const switchLayoutBefore = metricValue(mBeforeSwitch, "LayoutCount");
  const switchRecalcBefore = metricValue(mBeforeSwitch, "RecalcStyleCount");

  page.on("request", onEventReq);
  await page.locator(`a[href="/c/${conv1}"]`).first().click();
  await page.waitForURL(new RegExp(`/c/${conv1}$`), { timeout: 15000 });
  await page.waitForTimeout(500);
  page.off("request", onEventReq);

  const mAfterSwitch = await cdp.send("Performance.getMetrics");
  const switchLayouts = metricValue(mAfterSwitch, "LayoutCount") - switchLayoutBefore;
  const switchRecalcs = metricValue(mAfterSwitch, "RecalcStyleCount") - switchRecalcBefore;

  const composerSame = await page.evaluate(
    () => window.__composerTa !== null && window.__composerTa === document.querySelector("textarea"),
  );
  assert(
    composerSame,
    "Composer (<textarea>) stayed mounted across conv1 -> conv2 -> conv1 switches",
  );

  const resumedWithAfter = reopenEventUrls.some((u) => /[?&]after=[1-9]\d*/.test(u));
  assert(
    resumedWithAfter,
    `Warm chat reopen uses SSE ?after=<head> cursor (observed: ${JSON.stringify(reopenEventUrls)})`,
  );

  assert(
    reopenRscUrls.length <= BUDGETS.warm_chat_rsc_requests_max,
    `Warm chat switch fires <= ${BUDGETS.warm_chat_rsc_requests_max} Next.js _rsc requests (observed: ${JSON.stringify(reopenRscUrls)})`,
  );

  assert(
    switchLayouts <= BUDGETS.warm_chat_switch_layouts_max,
    `Warm chat switch triggers <= ${BUDGETS.warm_chat_switch_layouts_max} layouts (actual: ${switchLayouts})`,
  );
  assert(
    switchRecalcs <= BUDGETS.warm_chat_switch_recalc_styles_max,
    `Warm chat switch triggers <= ${BUDGETS.warm_chat_switch_recalc_styles_max} style recalcs (actual: ${switchRecalcs})`,
  );

  assert(
    pageErrors.length === 0,
    `0 uncaught page errors across entire run${pageErrors.length ? ` (${pageErrors.join("; ")})` : ""}`,
  );

  await browser.close();

  if (failures.length > 0) {
    console.error(`\n[perf-invariants] FAILED (${failures.length} violation(s))`);
    process.exit(1);
  }
  console.log("\n[perf-invariants] ALL INVARIANTS PASSED");
}

main().catch((err) => {
  console.error("[perf-invariants] Fatal error:", err);
  process.exit(1);
});

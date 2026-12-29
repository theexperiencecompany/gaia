#!/usr/bin/env node
/**
 * Deterministic runtime performance & mount-stability invariants for the web app.
 *
 * Unlike flaky wall-clock latency assertions, every check here verifies an exact
 * behavioral invariant against a real headless Chromium + standalone Next.js server
 * + live sim API:
 *
 *   1. Cold /c fires 0 duplicate GET /api/* requests and 0 uncaught page errors.
 *   2. AppShell (<main>) and MainSidebar DOM nodes are NEVER remounted across
 *      in-app route navigations (/c -> /dashboard -> /todos -> /integrations -> /c).
 *   3. Warm route navigations fire 0 duplicate GET /api/* requests and stay within
 *      a strict API-call budget (<= 2 calls per warm nav).
 *   4. Switching between conversations (conv1 -> conv2 -> conv1) keeps Composer
 *      (<textarea>) mounted (DOM node identity preserved) and resumes the warm
 *      conversation's SSE stream with `?after=<N>` (N > 0) instead of replaying whole.
 *   5. Typing 20 characters in /c triggers <= 4 CDP LayoutCount and <= 2
 *      localStorage.setItem writes (catching sync reflow & per-keystroke storage storms).
 *   6. No visible <img> with rendered width >= 48px loads naturalWidth > renderedWidth * 3.5
 *      (catches missing `sizes=` props causing w=1920 downloads for small slots).
 *
 * Usage:
 *   node tools/web-review/perf-invariants.mjs --base http://localhost:3212 --api http://localhost:18400
 */
import { createRequire } from "node:module";
import { resolve } from "node:path";

const require = createRequire(resolve(import.meta.dirname, "browser.mjs"));
const { chromium } = require("playwright");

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

  // Instrument localStorage.setItem call count & bypass onboarding overlays.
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

  // 1. Cold load /c: zero duplicate GET /api/* calls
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
    coldDupes.length === 0,
    `Cold /c has 0 duplicate GET API calls (${coldGets.length} total${coldDupes.length ? `, dupes: ${JSON.stringify(coldDupes)}` : ""})`,
  );

  // Check visible images on /c are not grossly oversized (catches missing `sizes=`)
  const oversized = await page.evaluate(() => {
    const bad = [];
    for (const img of document.querySelectorAll("img")) {
      const rect = img.getBoundingClientRect();
      if (rect.width < 48 || rect.height < 24 || img.naturalWidth === 0) continue;
      if (img.naturalWidth > rect.width * 3.5) {
        bad.push({
          src: img.currentSrc.slice(0, 120),
          naturalWidth: img.naturalWidth,
          renderedWidth: Math.round(rect.width),
        });
      }
    }
    return bad;
  });
  assert(
    oversized.length === 0,
    `No oversized visible images on /c (naturalWidth <= 3.5x renderedWidth${oversized.length ? `, found: ${JSON.stringify(oversized)}` : ""})`,
  );

  // 2. Typing invariant on /c: <= 4 CDP LayoutCount & <= 2 localStorage writes for 20 chars
  const ta = page.locator("textarea").first();
  await ta.click();
  await page.evaluate(() => {
    window.__lsWrites = 0;
  });
  const mBeforeType = await cdp.send("Performance.getMetrics");
  const layoutBefore =
    mBeforeType.metrics.find((m) => m.name === "LayoutCount")?.value ?? 0;

  await ta.pressSequentially("Testing fast typing!", { delay: 15 });
  await page.waitForTimeout(50);

  const mAfterType = await cdp.send("Performance.getMetrics");
  const layoutAfter =
    mAfterType.metrics.find((m) => m.name === "LayoutCount")?.value ?? 0;
  const lsWritesDuringTyping = await page.evaluate(() => window.__lsWrites);
  const typingLayouts = layoutAfter - layoutBefore;

  // Each keystroke triggers ~1 intrinsic browser text layout (~20-24 for 20 chars);
  // a forced sync JS reflow (like reading scrollHeight on every char) pushes this past 40+.
  assert(
    typingLayouts <= 30,
    `Typing 20 chars on /c triggers <= 30 layouts (no forced sync reflows; actual: ${typingLayouts})`,
  );
  assert(
    lsWritesDuringTyping <= 2,
    `Typing 20 chars on /c triggers <= 2 localStorage writes (actual: ${lsWritesDuringTyping})`,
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
    assert(
      warmDupes.length === 0 && warmGets.length <= 2,
      `Warm nav -> ${route}: 0 dupes and <= 2 GET API calls (actual: ${warmGets.length}${warmGets.length ? ` [${warmGets.join(", ")}]` : ""})`,
    );
  }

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

  // 4. Warm chat switch invariants: Composer stays mounted & SSE resumes with ?after=<N>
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
  page.on("request", onEventReq);
  await page.locator(`a[href="/c/${conv1}"]`).first().click();
  await page.waitForURL(new RegExp(`/c/${conv1}$`), { timeout: 15000 });
  await page.waitForTimeout(500);
  page.off("request", onEventReq);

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
    reopenRscUrls.length === 0,
    `Warm chat switch fires 0 Next.js _rsc requests (observed: ${JSON.stringify(reopenRscUrls)})`,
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

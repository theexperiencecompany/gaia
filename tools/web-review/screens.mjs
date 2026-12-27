#!/usr/bin/env node
/**
 * Holds every rendered screen to rules.mjs, light and dark, in one pass.
 *
 *   node screens.mjs [--base URL] [--out DIR] [--only keys] [--sizes desktop,phone] [--shard 1/3] [--workers N]
 *
 * One load per page, in several processes, since reading a tall picture keeps a core busy: the window grows to the page's height so one picture holds all of it, the theme
 * flips in place, hover is forced on everything at once, and each distinct menu or pop-up opens once
 * across the run. Before it judges the app it plants every bug in planted.mjs and fails if one gets by.
 * Writes <out>/screens/index.html (every screen, broken places outlined) and exits 1 on a finding.
 */
import { fork } from "node:child_process";
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { availableParallelism } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import sharp from "sharp";
import { chromium, newContext, OVERLAY_SELECTOR, resolveStep, within } from "./browser.mjs";
import { DEFAULT_OUT, WEB_BASE } from "./config.mjs";
import { ALLOWED } from "./allowed.mjs";
import { PLANTED } from "./planted.mjs";
import { collect, judge } from "./rules.mjs";
import { READY, WINDOWS } from "./windows.mjs";

const argv = process.argv.slice(2);
const arg = (n, d) => (argv.includes(`--${n}`) ? argv[argv.indexOf(`--${n}`) + 1] : d);
const BASE = arg("base", WEB_BASE.here);
const OUT = resolve(arg("out", DEFAULT_OUT));
const ONLY = arg("only")?.split(",");
const SEEN_AS = arg("sizes", "desktop,phone").split(",");
/** This machine's share of the pages, "1/3" being the first of three. */
const [PART, PARTS] = arg("shard", "1/1").split("/").map(Number);
if (!(Number.isInteger(PART) && Number.isInteger(PARTS) && PART >= 1 && PART <= PARTS)) throw new Error(`--shard takes a part of a whole, such as 1/3, not ${arg("shard")}`);
const WORKERS = Number(arg("workers", Math.min(8, availableParallelism())));
const DIR = join(OUT, "screens");
const THEMES = ["light", "dark"];
/** Each page is looked at as a window on a computer and as a phone's browser. */
const SIZES = { desktop: { width: 1440, height: 900 }, phone: { width: 390, height: 844 } };
/** A page that hangs is one page not seen, never a run that does not end. */
const PAGE_MS = 240_000;
/** Past this a page is its footer again, and Chromium tiles the picture. */
const MAX_HEIGHT = 9000;
const POPUPS = '[aria-haspopup]:not([aria-haspopup="false"]),[data-slot="select-trigger"]';
/** What unfolds in place; in the app's bars it is a panel over the page instead (notifications, the model picker). */
const FOLDS = `[aria-expanded="false"]:not(${POPUPS})`;
const BARS = "nav,header,[data-slot^=sidebar]";
/** This process judges the pages the parent hands it. */
const IS_WORKER = process.send !== undefined;

if (!IS_WORKER) rmSync(DIR, { recursive: true, force: true });
mkdirSync(DIR, { recursive: true });
/** Buttons that open a window and do not say so, as discover.mjs recorded them. */
const recorded = Object.entries(JSON.parse(readFileSync(new URL("./states.json", import.meta.url), "utf8")));
const OPENER = /^(modal|popup:(dialog|menu))$/;
/** A seeded workflow has a new id on every seed. */
const sameSeed = (key) => key.replace(/wf_\w+/, "wf");
const openersOf = (key) => [
  ...recorded.filter(([k]) => sameSeed(k) === sameSeed(key)).flatMap(([, steps]) => (Array.isArray(steps) ? steps.filter((o) => OPENER.test(o.kind)) : [])),
  ...WINDOWS.filter((w) => w.page.test(key)).map((w) => w.open),
];
const seed = JSON.parse(readFileSync(join(OUT, "seed-state.json"), "utf8"));
const inventory = JSON.parse(readFileSync(join(OUT, "inventory.json"), "utf8"));
/**
 * Cost-weighted LPT bin-packing across shards so heavy pages (landing, auth
 * reloads, multi-modal pages, seeded chats) spread evenly instead of clustering
 * in one shard under blind modulo indexing. Shard 1 gets initial load credit
 * for the PLANTED bug checks it runs alone.
 */
function shardWeight(target) {
  let weight = 4;
  if (target.url === "/") weight += 18;
  if (/^\/(signup|login|desktop-login)/.test(target.url)) weight += 16;
  if (/^\/workflows\/wf_/.test(target.url)) weight += 45;
  else if (/^\/(integrations|workflows)/.test(target.url)) weight += 6;
  if (/^\/c\/5eed/.test(target.url)) weight += 14;
  weight += openersOf(target.key).length * 3;
  return weight;
}
function pickShard(allTargets) {
  if (PARTS === 1) return allTargets;
  const loads = Array.from({ length: PARTS }, (_, idx) => (idx === 0 ? 15 : 0));
  const buckets = Array.from({ length: PARTS }, () => []);
  const ranked = allTargets
    .map((target, index) => ({ target, index, weight: shardWeight(target) }))
    .sort((a, b) => b.weight - a.weight || a.index - b.index);
  for (const { target, weight } of ranked) {
    let best = 0;
    for (let i = 1; i < PARTS; i += 1) {
      if (loads[i] < loads[best]) best = i;
    }
    buckets[best].push(target);
    loads[best] += weight;
  }
  return buckets[PART - 1];
}
const targets = pickShard(inventory.targets.filter((t) => !ONLY || ONLY.includes(t.key)));

const shots = [];
const failures = [];
const started = Date.now();
/** Seconds and calls per part of the work, over every process, so a slow run says which part was slow. */
const spent = {};
async function timed(part, work) {
  const from = performance.now();
  try { return await work(); } finally {
    spent[part] ??= { seconds: 0, calls: 0 };
    spent[part].seconds += (performance.now() - from) / 1000;
    spent[part].calls += 1;
  }
}

/** Per page: requests on their way, how many were ever asked for, and when that last changed. */
const network = new WeakMap();
function watchNetwork(page) {
  const seen = { open: 0, asked: 0, at: Date.now() };
  network.set(page, seen);
  const change = (by) => () => { seen.open += by; seen.at = Date.now(); };
  page.on("request", change(1));
  page.on("request", () => { seen.asked += 1; });
  page.on("requestfinished", change(-1));
  page.on("requestfailed", change(-1));
}
/** A loader with nothing on its way is how the page looks (a pulsing dot, a run in progress), not a page still loading. */
const NOTHING_COMING_MS = 2000;
async function tellWhenNothingComes(page, isOver) {
  while (!isOver()) {
    const { open: requests, at } = network.get(page);
    if (requests <= 0 && Date.now() - at > NOTHING_COMING_MS) return page.evaluate(() => { window.reviewNothingComes = true; }).catch(() => {});
    await new Promise((r) => setTimeout(r, 200));
  }
}

/** Two still frames in a row with no loader on screen; the app's clock is pinned, so this one is the browser's. Frames run while it waits and are held after it. */
const settle = (page, cap = 12_000) => timed("settle", async () => {
  let isOver = false;
  network.get(page).at = Date.now();
  tellWhenNothingComes(page, () => isOver);
  const waitedFor = await page.evaluate(
    (limit) =>
      new Promise((done) => {
        const loading = '[role=progressbar][aria-busy=true],[aria-busy="true"],[data-slot=spinner],[aria-label="Loading"],.animate-spin,.animate-pulse,.skeleton';
        window.reviewFrames.run();
        window.reviewNothingComes = false;
        const from = performance.now();
        let quiet = 0;
        let moved = "";
        const seen = new MutationObserver(([first]) => { quiet = 0; moved = `${first.type} in ${(first.target.closest?.("[class]") ?? first.target.parentElement)?.className}`; });
        seen.observe(document.documentElement, { subtree: true, childList: true, characterData: true });
        const tick = () => {
          const busy = window.reviewNothingComes ? undefined : [...document.querySelectorAll(loading)].find((e) => e.getClientRects().length) ?? [...document.images].find((i) => { if (i.complete) return false; const r = i.getBoundingClientRect(); return r.width > 0 && r.top < innerHeight && r.bottom > 0; });
          quiet = busy ? 0 : quiet + 1;
          const late = performance.now() - from > limit;
          if (quiet >= 4 || late) { seen.disconnect(); window.reviewFrames.hold(); done(late ? (busy ? `loading ${busy.outerHTML.slice(0, 160)}` : moved) : ""); } else setTimeout(tick, 60);
        };
        tick();
      }),
    cap,
  ).finally(() => { isOver = true; });
  if (waitedFor) console.log(`never still in ${cap / 1000}s: ${new URL(page.url()).pathname}: ${waitedFor}`);
});

/** Lets the page draw what changed since its frames were held, and holds them again. */
const redraw = (page) => page.evaluate(async () => {
  window.reviewFrames.run();
  await window.reviewFrames.drawn();
  window.reviewFrames.hold();
});

const finish = (page) =>
  page.evaluate(() => {
    for (const a of document.getAnimations()) if (a.effect?.getComputedTiming().endTime !== Number.POSITIVE_INFINITY) a.finish();
  });

const setTheme = (page, theme) => timed("theme", async () => {
  const { asked: before } = network.get(page);
  await page.evaluate(() => window.reviewFrames.run());
  await page.emulateMedia({ colorScheme: theme });
  const follows = () => page.evaluate((t) => document.documentElement.classList.contains(t) || !/\b(dark|light)\b/.test(document.documentElement.className), theme);
  for (let i = 0; i < 20 && !(await follows()); i += 1) await page.waitForTimeout(50);
  // A page outside the app's layout reads the theme once, as it boots.
  if (!(await follows())) { await page.reload({ waitUntil: "domcontentloaded" }); await arrive(page); }
  if (!(await follows())) throw new Error(`does not follow the ${theme} theme`);
  await redraw(page);
  // A picture only this theme shows is fetched on the switch (the footer's valley by day and by dusk).
  if (network.get(page).asked > before) await settle(page, 6000);
});

async function look(page, theme, scope, how) {
  // What was read and what was pictured must be one moment: a late image or reply that moved the page starts it over.
  let found = await timed("read", () => page.evaluate(collect, scope));
  let before = found;
  let file;
  for (let i = 0; ; i += 1) {
    file = await timed("picture", () => page.screenshot({ animations: "disabled", caret: "hide", scale: "css" }));
    const after = await timed("read", () => page.evaluate(collect, scope));
    const still = JSON.stringify(found) === JSON.stringify(after);
    before = found;
    found = after;
    if (still) break;
    // A demo that never stops: what stayed the same from one read to the next is judged, the moving part is not.
    if (i === 3) {
      for (const [part, items] of Object.entries(found)) {
        if (!["boxes", "texts", "icons", "marks"].includes(part)) continue;
        const same = new Set(before[part].map((x) => JSON.stringify(x)));
        found[part] = items.filter((x) => same.has(JSON.stringify(x)));
      }
      break;
    }
    await settle(page, 1500);
    await finish(page);
    found = await timed("read", () => page.evaluate(collect, scope));
  }
  const { data, info: { width, height, channels } } = await timed("decode", () => sharp(file).raw().toBuffer({ resolveWithObject: true }));
  const picture = {
    width,
    height,
    at: (x, y) => {
      const i = (Math.min(height - 1, Math.max(0, Math.round(y))) * width + Math.min(width - 1, Math.max(0, Math.round(x)))) * channels;
      return [data[i], data[i + 1], data[i + 2]];
    },
  };
  return { file, findings: await timed("judge", () => judge(found, picture, theme, how)) };
}

const excused = (f, page) => ALLOWED.some((a) => a.rule === f.rule && a.match.test(f.cls) && (!a.page || a.page.test(page)));

const hasLeft = (page) => new URL(page.url()).origin !== new URL(BASE).origin;

/** A page torn down mid-question may be on its way out of the app. */
const left = async (page) => {
  for (let i = 0; i < 30 && !page.isClosed() && !hasLeft(page); i += 1) await new Promise((r) => setTimeout(r, 100));
  return !page.isClosed() && hasLeft(page);
};

async function record(page, target, state, { scope, how, themes = THEMES } = {}) {
  for (const theme of themes) {
    if (hasLeft(page)) return;
    await setTheme(page, theme);
    const { file, findings } = await look(page, theme, scope, how);
    const name = `${process.pid}-${String(shots.length).padStart(4, "0")}.png`;
    shots.push({ page: target.size === "phone" ? `${target.key} (phone)` : target.key, width: SIZES[target.size].width, state, theme, name, findings: findings.filter((f) => !excused(f, target.key)) });
    writeFileSync(join(DIR, name), file);
  }
}

/** Forces :hover on every control at once, until the session it returns is detached. */
async function hoverAll(page) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("DOM.enable");
  await cdp.send("CSS.enable");
  const { root } = await cdp.send("DOM.getDocument", { depth: 0 });
  const { nodeIds } = await cdp.send("DOM.querySelectorAll", { nodeId: root.nodeId, selector: "a,button,[role=button],[role=option],[role=menuitem],[role=tab],.group,.cursor-pointer" });
  await Promise.all(nodeIds.map((nodeId) => cdp.send("CSS.forcePseudoState", { nodeId, forcedPseudoClasses: ["hover"] }).catch(() => {})));
  return cdp;
}

const grow = (page, size) => timed("grow", () => growTo(page, size));
async function growTo(page, { width, height: least }) {
  // On a page that scrolls as a whole, what is sized by the window (a hero, a fixed backdrop) keeps the size a
  // visitor sees; an app screen scrolls inside its window-sized shell, which has to grow.
  await page.evaluate(() => {
    if (innerHeight > 1000 || document.documentElement.scrollHeight < innerHeight + 50) return;
    const sized = /[\s:-]h-(screen|[sdl]vh)|\[[^\]]*\dvh/;
    const kept = [];
    for (const e of document.querySelectorAll("body *")) {
      const style = getComputedStyle(e);
      const isBackdrop = style.position === "fixed" && e.getBoundingClientRect().height > innerHeight * 0.8;
      if (!isBackdrop && !sized.test(` ${e.className}`)) continue;
      const { paddingTop, paddingBottom, marginTop, marginBottom } = style;
      const height = `${e.getBoundingClientRect().height}px`;
      kept.push([e, { paddingTop, paddingBottom, marginTop, marginBottom, ...(/h-(screen|[sdl]vh|\[)/.test(e.className) || isBackdrop ? { height, minHeight: height, maxHeight: "none" } : {}), ...(isBackdrop ? { bottom: "auto" } : {}) }]);
    }
    // Read first and written after, so pinning one does not resize the next.
    for (const [e, style] of kept) {
      const grows = /(^|[\s:])min-h-/.test(e.className);
      Object.assign(e.style, style, grows ? { height: "" } : {});
    }
  });
  const height = await page.evaluate(() => Math.max(document.documentElement.scrollHeight, ...[...document.querySelectorAll("body *")].filter((e) => /auto|scroll/.test(getComputedStyle(e).overflowY)).map((e) => e.scrollHeight + e.getBoundingClientRect().top)));
  await page.setViewportSize({ width, height: Math.min(MAX_HEIGHT, Math.max(least, Math.ceil(height))) });
  await redraw(page);
}

async function open(page, target) {
  await page.setViewportSize(SIZES[target.size]);
  const res = await timed("load", () => page.goto(BASE + target.url, { waitUntil: "domcontentloaded", timeout: 45_000 }));
  if ((res?.status() ?? 0) >= 400) throw new Error(`HTTP ${res.status()}`);
  await page.addStyleTag({ content: "nextjs-portal,[data-theme-tweaker]{display:none!important}" });
  await arrive(page);
}

/** The page shows what it is judged on, after a load or a reload. */
async function arrive(page) {
  const { pathname } = new URL(page.url());
  const ready = READY.find((r) => r.page.test(pathname));
  if (ready) await timed("ready", () => page.locator(ready.selector).first().waitFor({ timeout: 20_000 }));
  await settle(page);
  await finish(page);
}

/** Marks every control that opens something, in document order, so the marks are the same after a reload. */
async function openable(page, target) {
  for (const step of openersOf(target.key)) {
    const button = await resolveStep(page, step);
    if (await button.isVisible().catch(() => false)) await button.evaluate((e) => e.setAttribute("data-review-opener", ""));
  }
  return page.evaluate(([popups, folds_, bars]) => [...document.querySelectorAll(`${popups},${folds_},[data-review-opener]`)].filter((e) => e.matches(`${popups},[data-review-opener]`) || e.closest(bars)).flatMap((e, n) => {
    if (!e.checkVisibility({ visibilityProperty: true, opacityProperty: true })) return [];
    e.setAttribute("data-review-trigger", String(n));
    const label = (e.getAttribute("aria-label") || e.innerText || "").replace(/[\d\s]+/g, " ").trim().slice(0, 40);
    return [{ n, label, id: `${e.tagName}|${label}|${String(e.className).slice(0, 80)}` }];
  }), [POPUPS, FOLDS, BARS]);
}

async function visit(page, target) {
  // Dark first, so the one switch ends in light, where menus open: a sign-in page loads anew on each.
  await page.emulateMedia({ colorScheme: "dark" });
  await open(page, target);
  // An address may lead to another (a workflow's opens the list with its window up).
  const home = new URL(page.url()).pathname;
  await grow(page, SIZES[target.size]);
  await settle(page, 6000);
  await grow(page, SIZES[target.size]);
  await finish(page);
  for (const theme of THEMES.toReversed()) {
    await record(page, target, "page", { themes: [theme] });
    // A finger does not hover.
    if (target.size !== "desktop" || hasLeft(page)) continue;
    const cdp = await timed("hover", () => hoverAll(page));
    await record(page, target, "everything hovered", { how: { hovered: true }, themes: [theme] });
    await cdp.detach();
  }
  await page.setViewportSize(SIZES[target.size]);

  // A sign-in page sends the visitor on by itself; what it showed until then has been judged.
  if (hasLeft(page)) return;
  await setTheme(page, "light");
  const folds = await page.evaluate(([selector, bars]) => {
    const closed = [...document.querySelectorAll(selector)].filter((e) => e.getClientRects().length && !e.closest(`${bars},a`));
    for (const e of closed) e.click();
    return closed.length;
  }, [FOLDS, BARS]);
  if (folds) {
    await settle(page, 2500);
    if (new URL(page.url()).pathname === home) {
      await grow(page, SIZES[target.size]);
      await finish(page);
      await record(page, target, "everything unfolded");
    }
    await open(page, target);
  }

  for (const { n: first, label, id } of await claim((await openable(page, target)).map((t) => ({ ...t, id: `${target.size}|${t.id}` })))) {
    let n = first;
    const reopen = async () => { await open(page, target);
      // A part that loads late brings its controls with it.
      n = -1;
      for (let i = 0; i < 20 && n < 0; i += 1) { if (i) await page.waitForTimeout(250); n = (await openable(page, target)).find((t) => id.endsWith(`|${t.id}`))?.n ?? -1; }
     };
    const state = `open "${label || "unnamed"}"`;
    try {
      // A click may lead away, and Escape closes a page that is itself a window.
      if (new URL(page.url()).pathname !== home) await reopen();
      // Mounted in light, as a third-party part that reads the theme once would be.
      await setTheme(page, "light");
      const mark = () => page.locator(`[data-review-trigger="${n}"]`);
      if (!(await mark().isVisible().catch(() => false))) { await reopen(); await setTheme(page, "light"); }
      const trigger = mark();
      if (!(await trigger.isVisible().catch(() => false))) { failures.push(`${target.key} ${state}: gone before it could be opened`); continue; }
      // Something floats over a few of them: the keyboard opens those.
      await trigger.click({ timeout: 2000 }).catch(() => trigger.press("Enter", { timeout: 2000 }));
      await settle(page, 2500);
      await finish(page);
      if (new URL(page.url()).pathname !== home) continue;
      const isOverlay = await page.evaluate((selector) => [...document.querySelectorAll(selector)].some((e) => e.checkVisibility({ visibilityProperty: true })), OVERLAY_SELECTOR);
      await record(page, target, state, { scope: isOverlay ? OVERLAY_SELECTOR : undefined });
      await page.keyboard.press("Escape");
      await page.waitForTimeout(60);
    } catch (e) {
      failures.push(`${target.key} ${state}: ${String(e.message).split("\n")[0]}`);
    }
  }
}

/** The parent owns what has been opened: the sidebar's menu is one menu, not one per page. */
const answers = new Map();
let asked = 0;
const ask = (question) => new Promise((resolve_) => { asked += 1; answers.set(asked, resolve_); process.send({ id: asked, ...question }); });
const claim = (triggers) => (triggers.length ? ask({ claim: triggers }) : []);

async function work(browser) {
  const contexts = {};
  for (let job = await ask({ next: true }); job; job = await ask({ next: true })) {
    contexts[job.user] ??= await newContext(browser, { vp: { ...SIZES.desktop, deviceScaleFactor: 1 }, user: job.user, seed, cacheDir: join(OUT, "netcache"), log: { blocked: new Set(), fetched: new Set() }, theme: "light" });
    const page = await contexts[job.user].newPage();
    watchNetwork(page);
    let late;
    const deadline = new Promise((_, stop) => { late = setTimeout(() => stop(new Error(`not done in ${PAGE_MS / 1000}s`)), PAGE_MS); });
    try { await timed(`page ${job.key}`, () => Promise.race([job.bugs ? prove(page, job) : visit(page, job), deadline])); } catch (e) { if (!(await left(page))) failures.push(`${job.key} (${job.size}): ${String(e.message).split("\n")[0]}`); }
    clearTimeout(late);
    await within(3000, page.close().catch(() => {}));
  }
}

/** A rule that misses a bug we already had is no rule: each goes back on a real page and must be named. */
const missed = [];
async function prove(page, job) {
  await open(page, job);
  for (const { index, theme } of job.bugs) {
    const bug = PLANTED[index];
    await setTheme(page, theme);
    const put = await page.evaluate(bug.plant);
    const { findings } = await look(page, theme);
    await page.evaluate(() => { for (const e of document.querySelectorAll("[data-planted]")) e.remove(); });
    if (put === false) missed.push(`${bug.name}: nothing on ${bug.page} to plant it on`);
    else if (!findings.some((f) => f.rule === bug.rule && (f.cls + f.text).includes("planted"))) missed.push(`${bug.name} (${theme})`);
  }
}

if (IS_WORKER) {
  process.on("message", ({ id, answer }) => { answers.get(id)(answer); answers.delete(id); });
  const browser = await chromium.launch();
  await work(browser);
  await within(5000, browser.close());
  await new Promise((sent) => process.send({ done: { shots, failures, missed, spent, seconds: (Date.now() - started) / 1000 } }, sent));
  process.exit(0);
}

const plants = PART > 1 ? [] : PLANTED.flatMap((bug, index) => (bug.themes ?? THEMES).map((theme) => ({ index, theme, page: bug.page })));
const half = Math.ceil(plants.length / 2);
const jobs = [...[plants.slice(0, half), plants.slice(half)].filter((bugs) => bugs.length).map((bugs) => ({ key: "planted bugs", size: "desktop", url: bugs[0].page, user: "review", bugs })), ...targets.toSorted((a, b) => Number(b.user === "review") - Number(a.user === "review")).flatMap((t) => SEEN_AS.map((size) => ({ ...t, size })))];
const opened = new Set();
await Promise.all(Array.from({ length: Math.min(WORKERS, jobs.length) }, () => new Promise((done) => {
  const child = fork(fileURLToPath(import.meta.url), argv);
  let finished = false;
  child.on("message", (m) => {
    if (m.next) child.send({ id: m.id, answer: jobs.shift() ?? null });
    else if (m.claim) child.send({ id: m.id, answer: m.claim.filter((t) => !opened.has(t.id) && opened.add(t.id)) });
    else { finished = true; shots.push(...m.done.shots); failures.push(...m.done.failures); missed.push(...m.done.missed); console.log(`process ${m.done.seconds.toFixed(0)}s`); for (const [k, v] of Object.entries(m.done.spent)) { spent[k] ??= { seconds: 0, calls: 0 }; spent[k].seconds += v.seconds; spent[k].calls += v.calls; } }
  });
  child.on("exit", (code) => { if (!finished) failures.push(`a browser process died (exit ${code}); its pages were not judged`); done(); });
})));

const seen = new Map();
for (const shot of shots) for (const f of shot.findings) {
  const id = `${f.rule}|${f.cls}|${shot.theme}`;
  const entry = seen.get(id) ?? { ...f, theme: shot.theme, where: new Set() };
  entry.where.add(`${shot.page} · ${shot.state}`);
  seen.set(id, entry);
}
const findings = [...seen.values()].sort((a, b) => a.rule.localeCompare(b.rule));
writeFileSync(join(DIR, "findings.json"), JSON.stringify(findings.map((f) => ({ ...f, where: [...f.where] })), null, 1));
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
writeFileSync(join(DIR, "index.html"), `<!doctype html><meta charset=utf8><title>Every screen</title><style>body{font:14px system-ui;margin:24px;background:#888}main{display:grid;grid-template-columns:repeat(2,1fr);gap:16px}figure{margin:0;background:#fff;padding:8px;border-radius:8px}.shot{position:relative;max-height:900px;overflow:auto}.shot img{width:100%;display:block}.shot i{position:absolute;outline:2px solid red}</style><main>${shots.sort((a, b) => a.page.localeCompare(b.page) || a.name.localeCompare(b.name)).map((s) => `<figure><figcaption>${esc(s.page)} · ${esc(s.state)} · ${s.theme}${s.findings.length ? ` · ${s.findings.length} broken` : ""}</figcaption><div class=shot><img loading=lazy src="${s.name}">${s.findings.filter((f) => f.at).map((f) => `<i title="${esc(`${f.rule} ${f.detail}`)}" style="left:${(f.at[0] / s.width) * 100}%;top:calc(${f.at[1]} * 100cqw / ${s.width});width:${((f.at[2] - f.at[0]) / s.width) * 100}%"></i>`).join("")}</div></figure>`).join("")}</main>`);

for (const m of missed) console.log(`NOT CAUGHT  ${m}`);
for (const f of failures) console.log(`NOT SEEN    ${f}`);
for (const f of findings) console.log(`BROKEN      ${f.theme.padEnd(5)} ${f.rule} [${f.detail}] "${f.text}" ${f.cls.slice(0, 160)}\n              ${[...f.where].slice(0, 3).join(", ")}${f.where.size > 3 ? ` +${f.where.size - 3}` : ""}`);
for (const [k, v] of Object.entries(spent).sort(([, a], [, b]) => b.seconds - a.seconds)) console.log(`TIME ${v.seconds.toFixed(1).padStart(7)}s ${String(v.calls).padStart(5)}x ${k}`);
console.log(`\n${targets.length} pages, ${shots.length} pictures, ${findings.length} broken, ${failures.length} not seen, ${plants.length ? `${PLANTED.length - new Set(missed.map((m) => m.split(" (")[0])).size}/${PLANTED.length} planted bugs caught, ` : ""}${((Date.now() - started) / 1000).toFixed(0)}s -> ${join(DIR, "index.html")}`);
process.exit(findings.length || failures.length || missed.length ? 1 : 0);

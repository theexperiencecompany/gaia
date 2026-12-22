#!/usr/bin/env node
/**
 * Open every page in both themes, screenshot it, and measure whether its text can be read.
 *
 * Contrast is measured on pixels, not on CSS: each run of text is compared with a second
 * screenshot taken with all text hidden, so photos, gradients, blur and overlays count as
 * the reader sees them. A finding is text that is hard to read in light and was easier in
 * dark; what dark already gets wrong is not this theme's regression.
 *
 *   node scripts/theme-sweep.mjs --base http://localhost:3000 --out <dir> [--only <substring>]
 *
 * Exits 1 when light has findings. The report is <dir>/report.json; shots are <dir>/<theme>/.
 */
import { globSync } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium } from "playwright-core";
import sharp from "sharp";
import { VALID_SECTIONS } from "../src/features/settings/config/sectionKeys.ts";

const { values: args } = parseArgs({
  options: {
    base: { type: "string", default: "http://localhost:3000" },
    out: { type: "string" },
    only: { type: "string", default: "" },
    workers: { type: "string", default: "6" },
    chrome: { type: "string" },
  },
});
if (!args.out) throw new Error("theme-sweep: --out <dir> is required");

const APP = path.resolve(import.meta.dirname, "../src/app/[locale]");
const VIEWPORT = { width: 1440, height: 900 };
const MAX_PAGE_HEIGHT = 9000;
const NAVIGATION_TIMEOUT_MS = 60_000;
const IDLE_TIMEOUT_MS = 3000;
const PICTURE_TIMEOUT_MS = 8000;
const SETTLE_MS = 900;
const READABLE = 4.5;
const READABLE_LARGE = 3;
/** How far light may trail dark before a miss counts, so rounding is not a finding. */
const DARK_TOLERANCE = 0.9;
/** A picture or icon counts as gone when less than this share of what dark shows is left in light. */
const VISIBLE_SHARE = 0.4;
/** A white tile whose mark covers this much of it still reads, however little that is next to dark. */
const ENOUGH_SHARE = 0.12;
const VISIBLE_CONTRAST = 1.35;
const MAX_ICON_WIDTH = 420;
const SMEAR_MIN = 40;
const SMEAR_MAX = 700;
const THEMES = ["dark", "light"];

/** One real value for each dynamic segment; a page whose segment is not here fails the sweep by name. */
const PARAMS = {
  section: VALID_SECTIONS,
  priority: ["high"],
};

/** Every page.tsx as a URL. Dynamic marketing pages take their first link from the index page above them. */
function staticRoutes() {
  const routes = [];
  const dynamic = [];
  for (const file of globSync("**/page{.dev,}.tsx", { cwd: APP })) {
    const segments = path.dirname(file).split(path.sep).filter((s) => s !== "." && !/^\(.*\)$/.test(s));
    const open = segments.filter((s) => s.startsWith("["));
    const url = `/${segments.join("/")}`;
    if (!open.length) routes.push(url);
    else if (open.length === 1 && PARAMS[open[0].slice(1, -1)]) {
      for (const value of PARAMS[open[0].slice(1, -1)]) routes.push(url.replace(open[0], value));
    } else dynamic.push(url);
  }
  return { routes, dynamic };
}

/** The first link on any visited page that fits a dynamic route, e.g. /blog/[slug] -> /blog/some-post. */
function fillDynamic(dynamic, links, taken) {
  const found = [];
  const missing = [];
  for (const route of dynamic) {
    const pattern = new RegExp(`^${route.replace(/\[[^\]]+\]/g, "[^/?#]+")}$`);
    const link = [...links].find((l) => pattern.test(l) && !taken.has(l));
    if (link) found.push(link);
    else missing.push(route);
  }
  return { found, missing };
}

/** Runs in the page: every visible line of text with its box, colour and size. */
function collectText() {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 1;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const rgba = (color) => {
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = color;
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
    return [r, g, b, a / 255];
  };
  const runs = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const el = node.parentElement;
    if (!node.textContent.trim() || !el || el.closest("script,style,noscript,nextjs-portal,[data-theme-tweaker],[data-agentation-root],[aria-hidden=true]")) continue;
    if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const box = [...range.getClientRects()].find((r) => r.width > 3 && r.height > 5);
    if (!box) continue;
    const style = getComputedStyle(el);
    if (style.webkitTextFillColor === "rgba(0, 0, 0, 0)" || style.backgroundClip === "text") continue;
    let opacity = 1;
    let disabled = false;
    for (let e = el; e; e = e.parentElement) {
      opacity *= Number(getComputedStyle(e).opacity);
      disabled ||= e.matches(":disabled,[aria-disabled=true],[data-disabled=true]");
    }
    const color = rgba(style.color);
    const size = Number.parseFloat(style.fontSize);
    runs.push({
      text: node.textContent.trim().slice(0, 40),
      cls: String(el.className?.baseVal ?? el.className).slice(0, 140),
      where: el.closest("[data-fixture],section[id],header,footer,nav,aside,[role=dialog]")?.getAttribute("data-fixture") ?? "",
      left: box.left + scrollX,
      top: box.top + scrollY,
      width: box.width,
      height: box.height,
      color: [...color.slice(0, 3), color[3] * opacity],
      large: size >= 24 || (size >= 18.6 && Number(style.fontWeight) >= 700),
      disabled,
    });
  }
  return runs;
}

/** Runs in the page: every small image and icon, which text contrast says nothing about. */
function collectIcons(maxWidth) {
  return [...document.querySelectorAll("img,svg")]
    .filter((e) => !e.closest("nextjs-portal,[data-theme-tweaker],[data-agentation-root]") && !e.parentElement?.closest("svg") && e.checkVisibility({ opacityProperty: true, visibilityProperty: true }))
    .map((e) => {
      const box = e.getBoundingClientRect();
      const label = e.getAttribute("alt") || e.getAttribute("aria-label") || e.closest("[aria-label]")?.getAttribute("aria-label") || e.closest("a,button,li")?.textContent?.trim().slice(0, 30) || "";
      return { text: `<${e.tagName.toLowerCase()}> ${label}`, cls: String(e.className?.baseVal ?? e.className).slice(0, 140), left: box.left + scrollX, top: box.top + scrollY, width: box.width, height: box.height };
    })
    .filter((b) => b.width > 7 && b.height > 7 && b.width <= maxWidth);
}

/** The share of an icon's box that stands out from the page with the icon removed. */
function visibleShare(box, shown, removed) {
  let seen = 0;
  let total = 0;
  for (let y = Math.max(0, Math.floor(box.top)); y < Math.min(shown.height, box.top + box.height); y += 2) {
    for (let x = Math.max(0, Math.floor(box.left)); x < Math.min(shown.width, box.left + box.width); x += 2) {
      const i = (y * shown.width + x) * shown.channels;
      const at = (image) => [image.data[i], image.data[i + 1], image.data[i + 2]];
      total += 1;
      if (contrast(at(shown), at(removed)) >= VISIBLE_CONTRAST) seen += 1;
    }
  }
  return total ? seen / total : null;
}

async function pixels(png) {
  const { data, info } = await sharp(png).removeAlpha().raw().toBuffer({ resolveWithObject: true });
  return { data, width: info.width, height: info.height, channels: info.channels };
}

const channel = (v) => (v / 255 <= 0.03928 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4);
const luminance = ([r, g, b]) => 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** The contrast most of the text's box has: the 20th percentile over the painted pixels behind it. */
function measure(run, image) {
  const ratios = [];
  const step = Math.max(1, Math.floor(run.width / 24));
  for (let y = Math.max(0, Math.floor(run.top)); y < Math.min(image.height, run.top + run.height); y += 3) {
    for (let x = Math.max(0, Math.floor(run.left)); x < Math.min(image.width, run.left + run.width); x += step) {
      const i = (y * image.width + x) * image.channels;
      const back = [image.data[i], image.data[i + 1], image.data[i + 2]];
      const ink = run.color.slice(0, 3).map((c, k) => c * run.color[3] + back[k] * (1 - run.color[3]));
      ratios.push(contrast(ink, back));
    }
  }
  if (!ratios.length) return null;
  ratios.sort((a, b) => a - b);
  return Number(ratios[Math.floor(ratios.length * 0.2)].toFixed(2));
}

const textLength = (page) => page.evaluate(() => document.body?.innerText.length ?? 0).catch(() => -1);

async function visit(context, route, theme) {
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message.slice(0, 200)));
  try {
    const response = await page.goto(args.base + route, { waitUntil: "load", timeout: NAVIGATION_TIMEOUT_MS });
    // A page that redirects in the browser (login, onboarding) is measured where it lands.
    await page.waitForLoadState("networkidle", { timeout: IDLE_TIMEOUT_MS }).catch(() => {});
    let seen;
    do {
      seen = `${page.url()} ${await textLength(page)}`;
      await page.waitForTimeout(700);
    } while (`${page.url()} ${await textLength(page)}` !== seen);
    await page.addStyleTag({ content: "*,*::before,*::after{animation-duration:1ms!important;animation-delay:0s!important;transition:none!important;caret-color:transparent!important}nextjs-portal,[data-theme-tweaker]{display:none!important}" });
    // Scroll through once so sections that mount or fade in on view are on the page.
    await page.evaluate(async (max) => {
      for (let y = 0; y < Math.min(document.documentElement.scrollHeight, max); y += 700) {
        scrollTo(0, y);
        await new Promise((r) => setTimeout(r, 60));
      }
      scrollTo(0, 0);
    }, MAX_PAGE_HEIGHT);
    // App screens scroll inside a panel, so the window grows until the panel has nothing left to scroll.
    const hidden = await page.evaluate(() =>
      document.documentElement.scrollHeight > innerHeight ? 0 : Math.max(0, ...[...document.querySelectorAll("*")].filter((e) => /auto|scroll/.test(getComputedStyle(e).overflowY)).map((e) => e.scrollHeight - e.clientHeight)),
    );
    if (hidden) await page.setViewportSize({ width: VIEWPORT.width, height: Math.min(VIEWPORT.height + hidden, MAX_PAGE_HEIGHT) });
    await page.waitForTimeout(SETTLE_MS);
    // Lazy pictures count too: load every one, then give the last of them time to decode.
    await page.evaluate(async (max) => {
      const pictures = [...document.images];
      for (const picture of pictures) picture.loading = "eager";
      const settled = Promise.all(pictures.map((p) => p.decode().catch(() => {})));
      await Promise.race([settled, new Promise((r) => setTimeout(r, max))]);
    }, PICTURE_TIMEOUT_MS);
    if (new URL(page.url()).origin !== args.base || response?.status() === 404) return { skipped: response?.status() === 404 ? "404" : `left for ${new URL(page.url()).origin}` };
    // The 404 page renders outside the app's layout and is dark in both themes.
    if (await page.evaluate(() => !/\b(dark|light)\b/.test(document.documentElement.className))) return { skipped: "404" };
    const applied = await page.evaluate(() => document.documentElement.classList.contains("light"));
    if (applied !== (theme === "light")) throw new Error(`page did not render in ${theme}`);
    const runs = await page.evaluate(collectText);
    if (!runs.length) throw new Error(`nothing to read in ${theme}: the page rendered empty`);
    const height = await page.evaluate((max) => Math.min(document.documentElement.scrollHeight, max), MAX_PAGE_HEIGHT);
    const clip = { x: 0, y: 0, width: VIEWPORT.width, height: Math.max(height, page.viewportSize().height) };
    const name = route === "/" ? "home" : route.slice(1).replaceAll("/", "__");
    const shown = await pixels(await page.screenshot({ path: path.join(args.out, theme, `${name}.png`), fullPage: true, clip }));
    const icons = await page.evaluate(collectIcons, MAX_ICON_WIDTH);
    await page.addStyleTag({ content: "*,*::before,*::after,::placeholder{color:transparent!important;-webkit-text-fill-color:transparent!important;text-shadow:none!important}" });
    const bare = await page.screenshot({ fullPage: true, clip });
    const image = await pixels(bare);
    await page.evaluate((max) => {
      for (const e of document.querySelectorAll("img,svg")) if (e.getBoundingClientRect().width <= max) e.style.setProperty("visibility", "hidden", "important");
    }, MAX_ICON_WIDTH);
    const noIcons = await pixels(await page.screenshot({ fullPage: true, clip }));
    const links = await page.evaluate(() => [...document.querySelectorAll("a[href^='/']")].map((a) => a.getAttribute("href").split(/[?#]/)[0]));
    return {
      status: response?.status() ?? 0,
      landed: new URL(page.url()).pathname,
      errors,
      links,
      smears: theme === "light" ? smears(shown) : [],
      icons: icons.map((icon) => ({ ...icon, share: visibleShare(icon, shown, noIcons) })).filter((icon) => icon.share !== null),
      runs: runs.map((run) => ({ ...run, ratio: measure(run, image) })).filter((run) => run.ratio !== null),
    };
  } finally {
    await page.close();
  }
}

/** Text that is below the readable bar in light and reads worse than the same text in dark. */
function regressions(dark, light) {
  const inDark = new Map();
  for (const run of dark.runs) {
    const key = `${run.text}|${run.cls}`;
    inDark.set(key, Math.min(inDark.get(key) ?? Number.POSITIVE_INFINITY, run.ratio));
  }
  return light.runs.filter((run) => {
    if (run.disabled) return false;
    const bar = run.large ? READABLE_LARGE : READABLE;
    const before = inDark.get(`${run.text}|${run.cls}`) ?? bar;
    return run.ratio < bar && run.ratio < Math.min(before, bar) * DARK_TOLERANCE;
  });
}

/** Icons and pictures a reader sees in dark and has lost in light. */
function lostIcons(dark, light) {
  const inDark = new Map();
  for (const icon of dark.icons) inDark.set(`${icon.text}|${icon.cls}`, icon.share);
  return light.icons
    .filter((icon) => {
      const before = inDark.get(`${icon.text}|${icon.cls}`) ?? 0;
      return before > 0.05 && icon.share < Math.min(before * VISIBLE_SHARE, ENOUGH_SHARE);
    })
    .map((icon) => ({ ...icon, ratio: Number(icon.share.toFixed(2)), lost: true }));
}

/** The heights where most of the page's width slides from near-black to near-white: a dark picture smeared into a light page. */
function smears(image) {
  const columns = Array.from({ length: 15 }, (_, i) => Math.floor(((i + 0.5) * image.width) / 15));
  const hits = new Map();
  for (const x of columns) {
    const light = [];
    for (let y = 0; y < image.height; y += 4) {
      const i = (y * image.width + x) * image.channels;
      light.push(luminance([image.data[i], image.data[i + 1], image.data[i + 2]]));
    }
    for (let y = SMEAR_MIN / 4; y < light.length; y += 1) {
      for (const direction of [1, -1]) {
        const end = direction === 1 ? y : y - SMEAR_MIN / 4;
        if (light[end] < 0.85) continue;
        let at = end;
        let steps = 0;
        while (at - direction >= 0 && at - direction < light.length && light[at - direction] < light[at] && light[at] - light[at - direction] < 0.2) {
          at -= direction;
          steps += 1;
        }
        const length = steps * 4;
        if (light[at] < 0.08 && length >= SMEAR_MIN && length <= SMEAR_MAX) {
          const band = Math.round((end * 4) / 120) * 120;
          hits.set(band, (hits.get(band) ?? new Set()).add(x));
        }
      }
    }
  }
  return [...hits].filter(([, xs]) => xs.size >= columns.length * 0.6).map(([y]) => y);
}

const keyOf = (finding) => `${finding.text}|${finding.cls}`;

function compare(dark, light) {
  const faded = light.smears.map((y) => ({ ratio: 0, text: `dark smears into white at ${y}px`, cls: "" }));
  return [...regressions(dark, light), ...lostIcons(dark, light), ...faded];
}

async function pool(items, size, work) {
  const queue = [...items];
  await Promise.all(
    Array.from({ length: size }, async () => {
      while (queue.length) await work(queue.shift());
    }),
  );
}

const browser = await chromium.launch({ executablePath: args.chrome });
const contexts = Object.fromEntries(
  await Promise.all(
    THEMES.map(async (theme) => {
      const context = await browser.newContext({ viewport: VIEWPORT, reducedMotion: "reduce", colorScheme: theme });
      await context.addInitScript((t) => {
        localStorage.setItem("gaia-theme", t);
        // Both passes draw the same random greeting, card and picture, so they compare like with like.
        let seed = 7;
        Math.random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
      }, theme);
      // The app follows the account's light mode switch, so each pass sees it set to its own theme.
      await context.route("**/api/v1/features", async (route) => {
        const response = await route.fetch();
        const body = await response.json();
        const features = body.features?.map((f) => (f.key === "LIGHT_MODE" ? { ...f, enabled: theme === "light" } : f));
        await route.fulfill({ response, json: { ...body, features } });
      });
      return [theme, context];
    }),
  ),
);
for (const theme of THEMES) await fs.mkdir(path.join(args.out, theme), { recursive: true });

const report = [];
const links = new Set();
async function sweep(route) {
  try {
    const [dark, light] = [await visit(contexts.dark, route, "dark"), await visit(contexts.light, route, "light")];
    if (light.skipped) {
      report.push({ route, skipped: light.skipped, findings: [] });
      console.log(`skip ${route} (${light.skipped})`);
      return;
    }
    for (const link of light.links) links.add(link);
    let findings = compare(dark, light);
    // A finding has to repeat: a picture still decoding or a toast passing by is not a broken theme.
    if (findings.length) {
      const again = new Set(compare(await visit(contexts.dark, route, "dark"), await visit(contexts.light, route, "light")).map(keyOf));
      findings = findings.filter((f) => again.has(keyOf(f)));
    }
    report.push({ route, status: light.status, landed: light.landed, checked: light.runs.length, errors: light.errors, findings });
    const detail = findings.slice(0, 12).map((f) => `\n      ${f.ratio} "${f.text}" ${f.cls}`).join("");
    console.log(`${findings.length ? "FAIL" : "ok  "} ${route} (${light.runs.length} texts, ${light.icons.length} icons, ${findings.length} hard to see${light.landed === route ? "" : `, landed on ${light.landed}`})${detail}`);
  } catch (error) {
    report.push({ route, failed: error.message });
    console.log(`ERR  ${route}: ${error.message.split("\n")[0]}`);
  }
}

const { routes, dynamic } = staticRoutes();
const wanted = (route) => route.includes(args.only);
await pool(routes.filter(wanted), Number(args.workers), sweep);
const { found, missing } = fillDynamic(dynamic.filter(wanted), links, new Set(routes));
await pool(found, Number(args.workers), sweep);
await browser.close();

report.sort((a, b) => (b.findings?.length ?? 0) - (a.findings?.length ?? 0));
await fs.writeFile(path.join(args.out, "report.json"), JSON.stringify({ report, missing }, null, 1));
const bad = report.filter((r) => r.failed || r.findings.length);
console.log(`\n${report.length} pages, ${bad.length} with problems; no link found for: ${missing.join(", ") || "none"}`);
process.exit(bad.length ? 1 : 0);

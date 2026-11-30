#!/usr/bin/env node
/**
 * Capture the whole app, React and Effect branches, at desktop + mobile, and
 * build an HTML gallery plus a contact sheet. This is the human proof that the
 * routes actually render with the demo data; it is not a pixel gate.
 *
 * Usage (dev stack running, demo data seeded):
 *   WEB_PORT=3740 API_PORT=8740 node apps/web/scripts/effect-ui/screenshot-gallery.mjs
 */
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";
import sharp from "sharp";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WEB = path.resolve(HERE, "../..");
const ROOT = path.resolve(WEB, "../..");
const OUT = path.join(ROOT, ".context/screenshots");
const MANIFEST = path.join(WEB, "e2e/effect-ui/routes.generated.json");
const BASE = `http://localhost:${process.env.WEB_PORT ?? "3000"}`;
const API = `http://localhost:${process.env.API_PORT ?? "8000"}`;
const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "mobile", width: 390, height: 844 },
];

const only = process.env.SCREENSHOT_ROUTES?.split(",").filter(Boolean);
const routes = JSON.parse(readFileSync(MANIFEST, "utf8")).filter(
  (route) => !route.skip && (!only || only.includes(route.path)),
);

const slug = (route) =>
  route === "/" ? "home" : route.replace(/^\/+/, "").replace(/[^\w-]+/g, "-");

const screenshot = async (page, url, file) => {
  await page.addInitScript(() => {
    const style = document.createElement("style");
    style.textContent =
      "nextjs-portal,[data-sentry-feedback],#sentry-feedback,[id^='agentation']{display:none!important}";
    document.documentElement.appendChild(style);
  });
  await page.goto(`${BASE}${url}`, {
    waitUntil: "domcontentloaded",
    timeout: 60_000,
  });
  await page.waitForLoadState("networkidle", { timeout: 5_000 }).catch(() => {});
  if (url.includes("effect=1")) {
    const root = page.locator("[data-effect-ui-root]").first();
    await root.waitFor({ state: "visible", timeout: 30_000 }).catch(() => {});
    await page
      .waitForFunction(
        () =>
          (
            document.querySelector("[data-effect-ui-root]")?.textContent ?? ""
          ).trim().length > 0,
        { timeout: 30_000 },
      )
      .catch(() => {});
  }
  await page.waitForTimeout(1_500);
  // Next's dev overlay (including the issue badge) lives in a shadow root.
  await page
    .evaluate(() =>
      document.querySelectorAll("nextjs-portal").forEach((node) => node.remove()),
    )
    .catch(() => undefined);
  await page.screenshot({
    path: file,
    fullPage: false,
    animations: "disabled",
    caret: "hide",
  });
};

const main = async () => {
  if (!existsSync(MANIFEST)) {
    throw new Error("route manifest missing; run effect-ui:routes");
  }
  mkdirSync(OUT, { recursive: true });

  if (process.env.SEED_DEMO === "1") {
    execFileSync(process.execPath, [path.join(HERE, "seed-demo.mjs")], {
      cwd: WEB,
      env: {
        ...process.env,
        API_URL: `${API}/api/v1`,
        DEV_USER: process.env.DEV_USER ?? "effect-ui@gaia.local",
      },
      stdio: "inherit",
    });
  }

  const browser = await chromium.launch();
  const rows = [];
  for (const route of routes) {
    const name = slug(route.path);
    const row = { path: route.path, name, files: {} };
    for (const viewport of VIEWPORTS) {
      const context = await browser.newContext({
        viewport: { width: viewport.width, height: viewport.height },
        reducedMotion: "reduce",
      });
      const page = await context.newPage();
      const effectFile = path.join(
        OUT,
        `${name}-${viewport.name}-effect.png`,
      );
      const reactFile = path.join(OUT, `${name}-${viewport.name}-react.png`);
      await screenshot(page, `${route.path}?effect=1`, effectFile);
      await screenshot(page, route.path, reactFile);
      row.files[viewport.name] = {
        effect: path.relative(OUT, effectFile),
        react: path.relative(OUT, reactFile),
      };
      await context.close();
    }
    rows.push(row);
    console.log(`captured ${route.path}`);
  }

  const html = `<!doctype html>
<html><head><meta charset="utf-8"><title>GAIA Effect UI screenshots</title>
<style>
body{background:#111;color:#eee;font:14px Inter,system-ui;padding:24px}
h1{font:600 28px Georgia,serif}
section{border-top:1px solid #333;padding:18px 0}
h2{font-size:16px;margin:0 0 10px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
figure{margin:0}figcaption{color:#999;font-size:11px;margin-bottom:4px}
img{width:100%;border:1px solid #333;border-radius:8px;background:#000}
</style></head><body><h1>GAIA Effect UI — whole app</h1>
<p>Left: React fallback. Right: Effect UI. Captured from the same seeded dev user.</p>
${rows
  .map(
    (row) => `<section><h2>${row.path}</h2><div class="grid">
    <figure><figcaption>React</figcaption><img src="${row.files.desktop?.react ?? ""}"></figure>
    <figure><figcaption>Effect UI</figcaption><img src="${row.files.desktop?.effect ?? ""}"></figure>
  </div><div class="grid" style="margin-top:8px">
    <figure><figcaption>React mobile</figcaption><img src="${row.files.mobile?.react ?? ""}"></figure>
    <figure><figcaption>Effect mobile</figcaption><img src="${row.files.mobile?.effect ?? ""}"></figure>
  </div></section>`,
  )
  .join("")}
</body></html>`;
  writeFileSync(path.join(OUT, "index.html"), html);

  // Contact sheet: one thumbnail per route (Effect desktop), 4 columns.
  const thumbs = [];
  for (const row of rows) {
    const file = path.join(OUT, row.files.desktop.effect);
    if (!existsSync(file)) continue;
    thumbs.push({
      input: await sharp(file).resize(360, 225, { fit: "contain" }).toBuffer(),
      name: row.path,
    });
  }
  const cols = 4;
  const cellW = 380;
  const cellH = 250;
  const rowsN = Math.ceil(thumbs.length / cols);
  const composites = thumbs.map((thumb, index) => ({
    input: thumb.input,
    left: (index % cols) * cellW + 10,
    top: Math.floor(index / cols) * cellH + 10,
  }));
  const sheet = sharp({
    create: {
      width: cols * cellW,
      height: rowsN * cellH,
      channels: 3,
      background: "#111111",
    },
  }).composite(composites);
  await sheet.jpeg({ quality: 82 }).toFile(path.join(OUT, "contact-sheet.jpg"));

  console.log(`wrote ${OUT}/index.html and ${OUT}/contact-sheet.jpg`);
  await browser.close();
};

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});

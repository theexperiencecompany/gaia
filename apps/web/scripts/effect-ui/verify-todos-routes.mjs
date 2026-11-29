#!/usr/bin/env node
/**
 * Pixel gate for the Todos routes the main visual gate does not cover:
 * `/todos/completed` (the shell count bridge) and `/todos/project/[id]`
 * (the project fixture). Desktop and mobile, React branch against Effect
 * branch, on the same seeded rows.
 *
 * From apps/web against a running dev stack:
 *
 *   WEB_PORT=3740 API_PORT=8740 node scripts/effect-ui/verify-todos-routes.mjs
 *
 * Writes proofs to `.context/proofs/effect-ui-todos/` and exits 1 when the
 * content or the shell header differs beyond its allowance.
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { chromium } from "@playwright/test";
import sharp from "sharp";
import { seedDemo } from "./seed-demo.mjs";

const WEB_PORT = process.env.WEB_PORT ?? "3000";
const API_PORT = process.env.API_PORT ?? "8000";
const DEV_USER = process.env.DEV_USER ?? "effect-ui@gaia.local";
const BASE = `http://localhost:${WEB_PORT}`;
const API = `http://localhost:${API_PORT}/api/v1`;
const OUT = path.resolve(
  process.env.PROOF_DIR ?? "../../.context/proofs/effect-ui-todos",
);
const CONTENT_LIMIT = 0.002;

const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "mobile", width: 390, height: 844 },
];

const HEADER = "div.flex.w-full.items-center.justify-between";
const TASK_COUNT = "span.text-sm.text-zinc-400";
const CONTENT = "div.w-full.flex-1.overflow-y-auto.px-4";

const sameSize = (a, b) =>
  a.info.width === b.info.width && a.info.height === b.info.height;

async function compare(aPng, bPng) {
  const a = await sharp(aPng).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  const b = await sharp(bPng).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  if (!sameSize(a, b)) {
    return { ratio: 1, note: `size ${a.info.width}x${a.info.height} vs ${b.info.width}x${b.info.height}` };
  }
  let different = 0;
  for (let i = 0; i < a.data.length; i += 4) {
    const delta =
      Math.abs(a.data[i] - b.data[i]) +
      Math.abs(a.data[i + 1] - b.data[i + 1]) +
      Math.abs(a.data[i + 2] - b.data[i + 2]);
    if (delta > 24) different += 1;
  }
  return { ratio: different / (a.info.width * a.info.height), different };
}

async function capture(browser, viewport, url) {
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    reducedMotion: "reduce",
    colorScheme: "dark",
    timezoneId: "UTC",
  });
  // The dev API supports a per-browser bypass override, so the seed and the
  // page it verifies are the same user even when the stack's default differs.
  await context.addCookies([
    {
      name: "dev_bypass_user",
      value: DEV_USER,
      domain: "localhost",
      path: "/",
    },
  ]);
  const page = await context.newPage();
  await page.goto(`${BASE}${url}`, {
    waitUntil: "domcontentloaded",
    timeout: 60_000,
  });
  await page.locator("[data-index]").first().waitFor({
    state: "visible",
    timeout: 60_000,
  });
  await page.waitForLoadState("networkidle", { timeout: 5_000 }).catch(() => {});
  await page.addStyleTag({
    content:
      "nextjs-portal, [data-agentation-root] { display: none !important; }",
  });
  // A failed side request (the desktop release probe when GitHub is blocked)
  // raises the shell's error toast. It is not this route's content, and it
  // auto-dismisses; wait it out rather than diffing it.
  await page
    .getByText(/Server Error/)
    .first()
    .waitFor({ state: "detached", timeout: 8_000 })
    .catch(() => {});
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(() =>
    document.getAnimations().forEach((animation) => {
      try {
        animation.finish();
      } catch {
        // Infinite spinners only exist while a route is loading.
      }
    }),
  );

  // A server-rendered list can paint before the Effect root hydrates and
  // publishes its count. Both routes count their rendered rows, so wait for
  // the header to reach that number before measuring the settled page.
  const rows = await page.locator("[data-index]").count();
  const expected = new RegExp(`^${rows} task`);
  await page
    .locator(HEADER)
    .first()
    .locator(TASK_COUNT)
    .first()
    .filter({ hasText: expected })
    .waitFor({ state: "visible", timeout: 15_000 })
    .catch(() => {});
  await page.waitForTimeout(250);

  // Mongo does not promise row order; both branches get the same order so the
  // diff measures styling rather than a scheduler race.
  await page.evaluate(() => {
    const rows = [...document.querySelectorAll("[data-index]")];
    const parent = rows[0]?.parentElement;
    if (!parent) return;
    rows.sort((a, b) => (a.textContent ?? "").localeCompare(b.textContent ?? ""));
    rows.forEach((row, index) => {
      parent.appendChild(row);
      row.style.transform = `translateY(${16 + index * 42}px)`;
    });
  });

  const headerText = (await page.locator(HEADER).first().innerText()).replace(/\n/g, " | ");
  const header = await page.locator(HEADER).first().boundingBox();
  const content = await page.locator(CONTENT).first().boundingBox();
  const headerPng = await page.screenshot({ clip: header });
  const contentPng = await page.screenshot({ clip: content });
  await context.close();
  return { headerPng, contentPng, headerText };
}

await mkdir(OUT, { recursive: true });

const summary = await seedDemo({
  apiBaseUrl: API,
  email: DEV_USER,
  writeSummary: false,
  log: () => {},
});
const project = summary.projects.find((candidate) => candidate.key === "launch");
if (!project) throw new Error("demo seed returned no launch project");

const CASES = [
  {
    name: "todos-completed",
    react: "/todos/completed",
    effect: "/todos/completed?effect=1",
  },
  {
    name: "todos-project-launch",
    react: `/todos/project/${project.id}`,
    effect: `/todos/project/${project.id}?effect=1`,
    maxDiffRatio: 0.001,
  },
];

const browser = await chromium.launch();
let failed = false;

for (const testCase of CASES) {
  for (const viewport of VIEWPORTS) {
    const react = await capture(browser, viewport, testCase.react);
    const effect = await capture(browser, viewport, testCase.effect);
    const content = await compare(react.contentPng, effect.contentPng);
    const header = await compare(react.headerPng, effect.headerPng);
    const label = `${testCase.name}-${viewport.name}`;

    await writeFile(path.join(OUT, `${label}-react.png`), react.contentPng);
    await writeFile(path.join(OUT, `${label}-effect.png`), effect.contentPng);
    await writeFile(path.join(OUT, `${label}-react-header.png`), react.headerPng);
    await writeFile(path.join(OUT, `${label}-effect-header.png`), effect.headerPng);

    const headerMatches = react.headerText === effect.headerText;
    const contentPass = content.ratio <= (testCase.maxDiffRatio ?? CONTENT_LIMIT);
    const headerPass = header.ratio === 0 && headerMatches;
    if (!contentPass || !headerPass) failed = true;

    console.log(
      [
        `${label}:`,
        `content ${(content.ratio * 100).toFixed(3)}%${content.note ? ` (${content.note})` : ""}`,
        `header ${(header.ratio * 100).toFixed(3)}%`,
        headerMatches ? "text exact" : `text differs: ${react.headerText} vs ${effect.headerText}`,
        contentPass && headerPass ? "PASS" : "FAIL",
      ].join(" "),
    );
  }
}

await browser.close();

if (failed) {
  console.error("todos route parity failed");
  process.exit(1);
}
console.log("todos route parity passed");

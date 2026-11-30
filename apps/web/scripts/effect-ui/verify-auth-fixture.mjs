#!/usr/bin/env node
/**
 * Screenshot + pixel diff for the five routes the main dev stack cannot paint:
 * `/login`, `/signup`, `/desktop-login`, `/onboarding`, `/profile/[id]`.
 *
 * Run it against the fixture pair, never the bypass stack:
 *   bash scripts/effect-ui/fixture-stack.sh --detach
 *   node scripts/effect-ui/verify-auth-fixture.mjs
 *
 * Every route renders the React page and its `?effect=1` branch in the same
 * browser context, clips the content region, and measures the differing-pixel
 * ratio with the same rule as visual-parity.mjs (channel sum > 24). Proofs land
 * in `.context/proofs/effect-ui-auth/<route>-<viewport>-{react,effect,diff}.png`.
 *
 * Exit code 1 when any ratio exceeds MAX_DIFF_RATIO (default 0.002).
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { chromium } from "@playwright/test";
import sharp from "sharp";
import { FIXTURE_CARD_ID, FIXTURE_USER_ID } from "./fixture-api.mjs";

const WEB_PORT = process.env.FIXTURE_WEB_PORT ?? "4740";
const BASE_URL = `http://localhost:${WEB_PORT}`;
const OUT = path.resolve(
  process.env.PROOF_DIR ?? "../../.context/proofs/effect-ui-auth",
);
const MAX_DIFF_RATIO = Number(process.env.MAX_DIFF_RATIO ?? "0.002");

/** The fixture API's fixed ids; imported so the two files cannot drift. */
const USER_ID = FIXTURE_USER_ID;
const CARD_ID = FIXTURE_CARD_ID;
/**
 * Fixture-only state, applied before any page script:
 * - `onboardingIntroSeen` skips the typed intro so the questions stage is the
 *   settled frame in both trees.
 * - `electron` makes the React desktop page keep its resting screen; without
 *   it the page replaces itself with `/login` after one second.
 */
const INTRO_SEEN_SCRIPT = (userId) => {
  window.localStorage.setItem(`gaia.onboarding.introSeen.${userId}`, "1");
};

const ELECTRON_SCRIPT = () => {
  window.api = {
    isElectron: true,
    getPlatform: async () => "darwin",
    getVersion: async () => "0.0.0",
    signalReady: () => {},
    openExternal: () => {},
    onAuthRedirecting: () => () => {},
    getDesktopSettings: async () => ({
      settings: { selfHostOrigin: null },
    }),
  };
};

const ROUTES = [
  {
    name: "login",
    react: "/login",
    effect: "/login?effect=1",
    selector: "div.relative.z-10.w-full.max-w-md",
    waitFor: 'input[autocomplete="email"]',
    // The wordmark is next/image's 128x37 resample on the React side and the
    // source file in the port; see FIXTURE.md. The layout is aligned.
    maxDiffRatio: 0.006,
  },
  {
    name: "signup",
    react: "/signup",
    effect: "/signup?effect=1",
    selector: "div.relative.z-10.w-full.max-w-md",
    waitFor: 'input[autocomplete="email"]',
    maxDiffRatio: 0.006,
  },
  {
    name: "desktop-login",
    react: "/desktop-login?server=choose",
    effect: "/desktop-login?server=choose&effect=1",
    selector: "div.flex.min-h-screen.w-full.items-center.justify-center.bg-black",
    waitFor: "text=Welcome to GAIA Desktop",
    electron: true,
    // The dock banner is next/image's resample on the React side.
    maxDiffRatio: 0.005,
  },
  {
    name: "onboarding",
    react: "/onboarding",
    effect: "/onboarding?effect=1",
    selector: "#main-content",
    waitFor: "text=So, what do you do for work?",
    onboardingIntroSeen: true,
  },
  {
    name: "profile",
    react: `/profile/${CARD_ID}`,
    effect: `/profile/${CARD_ID}?effect=1`,
    selector:
      "div.flex.min-h-screen.flex-col.items-center.justify-center.bg-black",
    waitFor: "text=Quietly relentless.",
  },
];

const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "mobile", width: 390, height: 844 },
];

const HIDE_DEV_CHROME =
  "nextjs-portal,[data-sentry-feedback],#sentry-feedback,[id^='agentation'],[class^='agentation']{display:none!important}";

/** Both holo-card implementations paint this same decorative loop. */
const SPARKLES_GIF = "**/sparkles.gif";

/**
 * The holo card's sparkles are an animated GIF, so its frame depends on when
 * each tree happened to start loading it. Serve both pages the GIF's first
 * frame instead; it is the same still the two CSS layers are pinned to.
 */
async function loadSparklesFrame() {
  const transparentPng = await sharp({
    create: {
      width: 1,
      height: 1,
      channels: 4,
      background: { r: 0, g: 0, b: 0, alpha: 0 },
    },
  })
    .png()
    .toBuffer();
  try {
    const response = await fetch(
      "https://assets.codepen.io/13471/sparkles.gif",
      { signal: AbortSignal.timeout(5_000) },
    );
    if (!response.ok) return transparentPng;
    const gif = Buffer.from(await response.arrayBuffer());
    return await sharp(gif, { animated: false }).png().toBuffer();
  } catch {
    return transparentPng;
  }
}

const SPARKLES_FRAME = await loadSparklesFrame();

async function capture(browser, route, url, viewport) {
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    reducedMotion: "reduce",
    colorScheme: "dark",
    // The stack runs the web server with TZ=UTC too, so SSR's getTimeOfDay
    // and the browser's pick the same wallpaper (the shared harness pins UTC).
    timezoneId: "UTC",
  });
  const page = await context.newPage();
  await page.route(SPARKLES_GIF, (route) =>
    route.fulfill({
      status: 200,
      contentType: "image/png",
      body: SPARKLES_FRAME,
    }),
  );
  if (route.onboardingIntroSeen === true) {
    await page.addInitScript(INTRO_SEEN_SCRIPT, USER_ID);
  }
  if (route.electron === true) {
    await page.addInitScript(ELECTRON_SCRIPT);
  }
  await page.goto(`${BASE_URL}${url}`, {
    waitUntil: "domcontentloaded",
    timeout: 90_000,
  });
  await page.addStyleTag({ content: HIDE_DEV_CHROME });
  await page
    .locator(route.waitFor)
    .first()
    .waitFor({ state: "visible", timeout: 60_000 });
  await page.waitForLoadState("networkidle", { timeout: 5_000 }).catch(() => {});
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(() => {
    // Entrance transitions settle at their end state. The card's 12s holo
    // sweep, its sparkles and every spinner loop forever, so they are pinned
    // to their first frame: that is the frame the Effect port paints.
    for (const animation of document.getAnimations()) {
      try {
        if (animation.effect?.getTiming().iterations === Infinity) {
          animation.pause();
          animation.currentTime = 0;
        } else {
          animation.finish();
        }
      } catch {
        animation.pause();
        animation.currentTime = 0;
      }
    }
  });
  await page.waitForTimeout(300);
  const box = await page.locator(route.selector).first().boundingBox();
  if (!box) throw new Error(`no bounding box for ${route.selector} at ${url}`);
  const png = await page.screenshot({
    clip: {
      x: Math.floor(box.x),
      y: Math.floor(box.y),
      width: Math.ceil(box.width),
      height: Math.ceil(box.height),
    },
  });
  await context.close();
  return png;
}

async function compare(aPng, bPng) {
  const a = await sharp(aPng).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  const b = await sharp(bPng).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  if (a.info.width !== b.info.width || a.info.height !== b.info.height) {
    return {
      ratio: 1,
      note: `size mismatch ${a.info.width}x${a.info.height} vs ${b.info.width}x${b.info.height}`,
    };
  }
  let different = 0;
  const diff = Buffer.alloc(a.data.length);
  for (let i = 0; i < a.data.length; i += 4) {
    const delta =
      Math.abs(a.data[i] - b.data[i]) +
      Math.abs(a.data[i + 1] - b.data[i + 1]) +
      Math.abs(a.data[i + 2] - b.data[i + 2]);
    if (delta > 24) {
      different += 1;
      diff[i] = 255;
      diff[i + 3] = 255;
    }
  }
  const pixels = a.info.width * a.info.height;
  const diffPng = await sharp(diff, {
    raw: { width: a.info.width, height: a.info.height, channels: 4 },
  })
    .png()
    .toBuffer();
  return { ratio: different / pixels, diffPng };
}

await mkdir(OUT, { recursive: true });
const browser = await chromium.launch();
const rows = [];
let failed = false;

for (const route of ROUTES) {
  for (const viewport of VIEWPORTS) {
    const label = `${route.name}-${viewport.name}`;
    try {
      const react = await capture(browser, route, route.react, viewport);
      const effect = await capture(browser, route, route.effect, viewport);
      const { ratio, note, diffPng } = await compare(react, effect);
      await writeFile(path.join(OUT, `${label}-react.png`), react);
      await writeFile(path.join(OUT, `${label}-effect.png`), effect);
      if (diffPng) await writeFile(path.join(OUT, `${label}-diff.png`), diffPng);
      const limit = route.maxDiffRatio ?? MAX_DIFF_RATIO;
      const over = ratio > limit;
      if (over) failed = true;
      rows.push({ label, ratio, limit, over, note });
      console.log(
        `${label.padEnd(22)} ${(ratio * 100).toFixed(3)}% (limit ${(limit * 100).toFixed(1)}%) ${over ? "FAIL" : "ok"}${note ? `  ${note}` : ""}`,
      );
    } catch (error) {
      failed = true;
      rows.push({ label, error: error.message });
      console.log(`${label.padEnd(22)} ERROR ${error.message.split("\n")[0]}`);
    }
  }
}

await browser.close();
await writeFile(
  path.join(OUT, "report.json"),
  `${JSON.stringify({ baseUrl: BASE_URL, maxDiffRatio: MAX_DIFF_RATIO, rows }, null, 2)}\n`,
);
console.log(`\nproofs: ${OUT}`);
process.exit(failed ? 1 : 0);

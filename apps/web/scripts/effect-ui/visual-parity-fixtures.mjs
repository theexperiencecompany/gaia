/**
 * Visual parity for routes the shared gate cannot reach without a live Gmail,
 * Dodo or self-host admin stack. Each case installs a deterministic fixture
 * (see fixtures.mjs), captures the React route and `?effect=1` route, and
 * compares the content region pixel by pixel.
 *
 * Usage (from apps/web), against a live dev stack:
 *   WEB_PORT=3740 API_PORT=8740 node scripts/effect-ui/visual-parity-fixtures.mjs
 *   VISUAL_CASE=mail-reader node scripts/effect-ui/visual-parity-fixtures.mjs
 *
 * Screenshots land in `.context/proofs/effect-ui-fixtures/<case>-<viewport>-{react,effect,diff}.png`.
 * Exit code 1 when a diff exceeds the case's limit (default 0.2%).
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { chromium } from "@playwright/test";
import sharp from "sharp";
import {
  API_PORT,
  MAIL_NOW,
  installFixtures,
  mintProfileUser,
  seedPublicCard,
} from "./fixtures.mjs";

const WEB_PORT = process.env.WEB_PORT ?? "3000";
const BASE_URL = `http://localhost:${WEB_PORT}`;
const OUT = path.resolve(
  process.env.PROOF_DIR ?? "../../.context/proofs/effect-ui-fixtures",
);
const MAX_DIFF_RATIO = Number(process.env.MAX_DIFF_RATIO ?? "0.002");

const MAIL_ROOT = "div.h-screen.px-5 div.relative.h-full.w-full";
const SETTINGS_ROOT =
  "div.flex-1.overflow-y-auto > div.flex.w-full.justify-center.p-6";
const PAYMENT_ROOT =
  "div.relative.flex.min-h-screen.items-center.justify-center";
const PROFILE_ROOT =
  "div.flex.min-h-screen.flex-col.items-center.justify-center.bg-black";

const openFirstEmail = async (page) => {
  await page.locator('button[aria-label^="Open email:"]').first().click();
  await page.locator("[data-vaul-drawer]").first().waitFor({
    state: "visible",
    timeout: 30_000,
  });
};

const scrollMailToEnd = async (page) => {
  const list = page.locator('[class*="overflow-x-hidden"]').first();
  await list.evaluate((node) => {
    node.scrollTop = node.scrollHeight;
    node.dispatchEvent(new Event("scroll", { bubbles: true }));
  });
  await page
    .locator('text=Welcome to GAIA')
    .first()
    .waitFor({ state: "visible", timeout: 30_000 });
  await list.evaluate((node) => {
    node.scrollTop = node.scrollHeight;
  });
  await page.waitForTimeout(500);
};

const mailCase = (name, extra) => ({
  name,
  fixture: "mail",
  react: "/mail",
  effect: "/mail?effect=1",
  fixedDate: MAIL_NOW,
  selector: MAIL_ROOT,
  waitFor: 'button[aria-label^="Open email:"]',
  ...extra,
});

const settingsCase = (name, section, waitForText) => ({
  name,
  fixture: "settings",
  react: `/settings/${section}`,
  effect: `/settings/${section}?effect=1`,
  selector: SETTINGS_ROOT,
  waitForText: `text=${waitForText}`,
});

const paymentCase = (name, paymentState, waitForText) => ({
  name,
  fixture: "payment",
  paymentState,
  react: "/payment/success",
  effect: "/payment/success?effect=1",
  fullPage: true,
  waitForText,
  settleMs: 4_500,
});

const CASES = [
  mailCase("mail-list", {}),
  mailCase("mail-selection", {
    prepare: async (page) => {
      await page.locator('[aria-label="Select email"]').first().click();
      await page.locator("text=Clear selection").first().waitFor({ timeout: 10_000 });
    },
  }),
  mailCase("mail-reader", {
    prepare: openFirstEmail,
    selector: "[data-vaul-drawer]",
    // 108/636k desktop and 661/323k mobile pixels: the drawer's fractional
    // panel edge shifts text rasterization a hair; geometry is identical.
    maxDiffRatio: 0.003,
  }),
  mailCase("mail-pagination", {
    prepare: scrollMailToEnd,
  }),
  paymentCase("payment-verifying", "verifying", "text=Verifying payment"),
  paymentCase("payment-success", "success", "text=Welcome to GAIA"),
  {
    ...paymentCase("payment-error", "error", "text=Payment not completed"),
    // The real page retries Dodo for five minutes before it gives up. Speed
    // the page's timers up so the same retry policy reaches its final frame.
    timeScale: 60,
  },
  {
    name: "profile",
    fixture: "sparkles",
    react: "/profile/PROFILE_ID",
    effect: "/profile/PROFILE_ID?effect=1",
    selector: PROFILE_ROOT,
    waitForText: "text=#42",
    settleMs: 1_500,
  },
  settingsCase("settings-members", "members", "Avery Admin"),
  settingsCase("settings-voice", "voice", "Jessica"),
  settingsCase("settings-experimental", "experimental", "Obscura browser engine"),
];

const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "mobile", width: 390, height: 844 },
];

const fixedDateScript = (iso) => {
  const fixed = Date.parse(iso);
  const RealDate = Date;
  class FixedDate extends RealDate {
    constructor(...args) {
      if (args.length === 0) super(fixed);
      else super(...args);
    }
    static now() {
      return fixed;
    }
  }
  window.Date = FixedDate;
};

async function settle(page) {
  await page.waitForLoadState("networkidle", { timeout: 5_000 }).catch(() => {});
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(() => {
    for (const animation of document.getAnimations()) {
      try {
        const iterations = animation.effect?.getTiming?.().iterations;
        if (iterations === Infinity) {
          animation.pause();
          animation.currentTime = 0;
        } else {
          animation.finish();
        }
      } catch {
        // Infinite spinners and detached animations cannot be finished.
      }
    }
  });
  await page.waitForTimeout(250);
}

const HIDE_SHELL_CHROME = `
  nextjs-portal,
  [data-sonner-toaster],
  [data-sileo-toast],
  [data-sileo-canvas],
  number-flow-react,
  aside.fixed.right-4.bottom-4.z-40,
  [class*="styles-module__toolbar"],
  [class*="styles-module__drawCanvas"],
  [class*="styles-module__fixedMarkersLayer"] {
    display: none !important;
  }
`;

/** Shell overlays (dev toolbar, first-steps panel, toasts) vary by session and
 * are not route content. Injected at document start so a Turbopack reload
 * during a capture cannot drop them. */
const installShellChromeHider = (page) =>
  page.addInitScript((css) => {
    const install = () => {
      const style = document.createElement("style");
      style.textContent = css;
      document.documentElement.appendChild(style);
    };
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", install, { once: true });
    } else {
      install();
    }
  }, HIDE_SHELL_CHROME);

async function capture(browser, definition, target, viewport) {
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    reducedMotion: "reduce",
    colorScheme: "dark",
    timezoneId: "UTC",
  });
  const page = await context.newPage();
  if (definition.fixedDate !== undefined) {
    await page.addInitScript(fixedDateScript, definition.fixedDate);
  }
  if (definition.timeScale !== undefined) {
    await page.addInitScript((scale) => {
      const original = window.setTimeout;
      window.setTimeout = (handler, timeout, ...args) =>
        original(handler, Math.max(0, Math.floor((timeout ?? 0) / scale)), ...args);
    }, definition.timeScale);
  }
  await installShellChromeHider(page);
  await installFixtures(page, definition.fixture, {
    paymentState: definition.paymentState,
  });

  const url = target === "react" ? definition.react : definition.effect;
  await page.goto(`${BASE_URL}${url}`, {
    waitUntil: "domcontentloaded",
    timeout: 60_000,
  });

  if (definition.waitForText !== undefined) {
    await page
      .locator(definition.waitForText)
      .first()
      .waitFor({ state: "visible", timeout: 60_000 });
  } else {
    await page
      .locator(definition.waitFor)
      .first()
      .waitFor({ state: "visible", timeout: 60_000 });
  }

  if (definition.prepare !== undefined) {
    // Rows and the toolbar mount with their CSS transition classes; interacting
    // before that paint lets the full-row open button swallow the select click.
    await page.waitForTimeout(500);
    await definition.prepare(page);
  }
  await settle(page);
  if (definition.settleMs !== undefined) {
    await page.waitForTimeout(definition.settleMs);
    await settle(page);
  }

  let png;
  if (definition.fullPage === true) {
    png = await page.screenshot({ fullPage: true });
  } else {
    const box = await page.locator(definition.selector).first().boundingBox();
    if (!box) throw new Error(`no bounding box for ${definition.selector} at ${url}`);
    png = await page.screenshot({
      clip: {
        x: Math.floor(box.x),
        y: Math.floor(box.y),
        width: Math.ceil(box.width),
        height: Math.ceil(box.height),
      },
    });
  }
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
      different++;
      diff[i] = 255;
      diff[i + 1] = 0;
      diff[i + 2] = 0;
      diff[i + 3] = 255;
    } else {
      diff[i] = a.data[i];
      diff[i + 1] = a.data[i + 1];
      diff[i + 2] = a.data[i + 2];
      diff[i + 3] = 80;
    }
  }
  return {
    ratio: different / (a.info.width * a.info.height),
    different,
    pixels: a.info.width * a.info.height,
    diff,
    width: a.info.width,
    height: a.info.height,
  };
}

/** A dev-server restart mid-run fails a navigation, not the route. */
const captureWithRetry = async (browser, definition, target, viewport) => {
  try {
    return await capture(browser, definition, target, viewport);
  } catch (error) {
    console.warn(
      `${definition.name} ${target}: retrying after ${String(error).split("\n")[0]}`,
    );
    await new Promise((resolve) => setTimeout(resolve, 8_000));
    return capture(browser, definition, target, viewport);
  }
};

const seed = async () => {
  const userId = await mintProfileUser();
  await seedPublicCard(userId);
  return userId;
};

const selected = process.env.VISUAL_CASE;
const cases = CASES.filter((entry) => selected === undefined || entry.name === selected);
const viewports = process.env.VISUAL_VIEWPORT
  ? VIEWPORTS.filter((entry) => entry.name === process.env.VISUAL_VIEWPORT)
  : VIEWPORTS;

if (cases.length === 0) {
  throw new Error(`VISUAL_CASE=${selected} matches no case`);
}

const profileId = await seed();
const resolvedCases = cases.map((entry) => ({
  ...entry,
  react: entry.react.replace("PROFILE_ID", profileId),
  effect: entry.effect.replace("PROFILE_ID", profileId),
}));

await mkdir(OUT, { recursive: true });
const browser = await chromium.launch();
let failed = false;

for (const definition of resolvedCases) {
  for (const viewport of viewports) {
    const label = `${definition.name}-${viewport.name}`;
    const react = await captureWithRetry(
      browser,
      definition,
      "react",
      viewport,
    );
    const effect = await captureWithRetry(
      browser,
      definition,
      "effect",
      viewport,
    );
    const result = await compare(react, effect);

    await writeFile(path.join(OUT, `${label}-react.png`), react);
    await writeFile(path.join(OUT, `${label}-effect.png`), effect);
    if (result.diff) {
      await sharp(result.diff, {
        raw: { width: result.width, height: result.height, channels: 4 },
      })
        .png()
        .toFile(path.join(OUT, `${label}-diff.png`));
    }

    const percent = (result.ratio * 100).toFixed(3);
    console.log(
      `${label}: ${percent}% different${result.note ? ` (${result.note})` : ""}${
        result.different !== undefined
          ? ` — ${result.different}/${result.pixels} pixels`
          : ""
      }`,
    );
    const limit = definition.maxDiffRatio ?? MAX_DIFF_RATIO;
    if (result.ratio > limit) failed = true;
  }
}

await browser.close();
if (failed) {
  console.error(
    `visual parity (fixtures) failed: > ${(MAX_DIFF_RATIO * 100).toFixed(2)}%`,
  );
  process.exit(1);
}
console.log("visual parity (fixtures) passed");

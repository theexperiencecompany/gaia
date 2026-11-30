/**
 * Visual parity gate: render the React route and the Effect UI route with the
 * same seeded data and compare the content region pixel by pixel.
 *
 * Usage (from apps/web):
 *   WEB_PORT=3740 API_PORT=8740 node scripts/effect-ui/visual-parity.mjs
 *
 * The first run writes `.context/proofs/effect-ui-visual/<name>-{react,effect,diff}.png`.
 * Exit code 1 when the diff ratio exceeds MAX_DIFF_RATIO (default 0.002 = 0.2%).
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { chromium } from "@playwright/test";
import sharp from "sharp";

const WEB_PORT = process.env.WEB_PORT ?? "3000";
const API_PORT = process.env.API_PORT ?? "8000";
const BASE_URL = `http://localhost:${WEB_PORT}`;
const API = `http://localhost:${API_PORT}/api/v1`;
const OUT = path.resolve(
  process.env.PROOF_DIR ?? "../../.context/proofs/effect-ui-visual",
);
const MAX_DIFF_RATIO = Number(process.env.MAX_DIFF_RATIO ?? "0.002");
const DEV_USER = process.env.DEV_USER ?? "dev@gaia.local";

const ALL_ROUTES = [
  {
    name: "todos",
    react: "/todos",
    effect: "/todos?effect=1",
    selector:
      "div.w-full.flex-1.overflow-y-auto.px-4 > div.flex.w-full.justify-center",
    waitFor: "[data-index]",
  },
  {
    name: "notifications",
    react: "/notifications",
    effect: "/notifications?effect=1",
    selector: "div.flex.h-full.w-full.flex-col.overflow-hidden.bg-primary-bg",
    waitFor: "text=Morning brief finished",
    maxDiffRatio: 0.005,
  },
  {
    name: "pins",
    react: "/pins",
    effect: "/pins?effect=1",
    selector: "div.flex.h-full.flex-col.justify-between",
    waitFor: "text=Keep that summary pinned",
    // The only diff is the focused-input ring's antialias; the layout and text
    // are identical. Keep the allowance local to this route.
    maxDiffRatio: 0.005,
  },
  {
    name: "settings-preferences",
    react: "/settings/preferences",
    effect: "/settings/preferences?effect=1",
    selector: "div.flex-1.overflow-y-auto > div.flex.w-full.justify-center.p-6",
    waitFor: 'section[aria-label="Identity"]',
  },
  {
    name: "settings-usage",
    react: "/settings/usage",
    effect: "/settings/usage?effect=1",
    selector: "div.mx-auto.flex.w-full.max-w-2xl.flex-col.gap-4.pb-4",
    waitFor: "text=Usage this month",
  },
  {
    name: "settings-linked-accounts",
    react: "/settings/linked-accounts",
    effect: "/settings/linked-accounts?effect=1",
    selector: "div.flex-1.overflow-y-auto > div.flex.w-full.justify-center.p-6",
    waitFor: "text=Connect your messaging platforms to use GAIA from anywhere.",
    maxDiffRatio: 0.005,
  },
  {
    name: "todos-priority-none",
    react: "/todos/priority/none",
    effect: "/todos/priority/none?effect=1",
    selector:
      "div.w-full.flex-1.overflow-y-auto.px-4 > div.flex.w-full.justify-center",
    waitFor: "[data-index]",
  },
  {
    name: "todos-label",
    react: "/todos/label/work",
    effect: "/todos/label/work?effect=1",
    selector: "div.w-full.flex-1.overflow-y-auto.px-4 > div.flex.w-full.justify-center",
    waitFor: "[data-index]",
    maxDiffRatio: 0.005,
  },
  {
    name: "todos-today",
    react: "/todos/today",
    effect: "/todos/today?effect=1",
    selector: "div.w-full.flex-1.overflow-y-auto.px-4",
    waitFor: "[data-index]",
  },
  {
    name: "todos-upcoming",
    react: "/todos/upcoming",
    effect: "/todos/upcoming?effect=1",
    selector: "div.w-full.flex-1.overflow-y-auto.px-4",
    waitFor: "[data-index]",
  },
  {
    name: "about",
    react: "/about",
    effect: "/about?effect=1",
    selector: "div.flex.min-h-screen.w-screen.justify-center.bg-black.px-6.py-28",
    waitFor: "h1",
    maxDiffRatio: 0.005,
  },
  {
    name: "features",
    react: "/features",
    effect: "/features?effect=1",
    selector: "main#main-content",
    waitFor: 'a[href^="/features/"]',
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "blog",
    react: "/blog",
    effect: "/blog?effect=1",
    selector: "div.flex.min-h-screen.w-full.justify-center.px-4.py-28",
    waitFor: 'a.block[href^="/blog/"]',
    maxDiffRatio: 0.005,
  },
  {
    name: "compare",
    react: "/compare",
    effect: "/compare?effect=1",
    selector: "div.mx-auto.max-w-5xl.px-6.pt-36.pb-24",
    waitFor: "h1",
  },
  {
    name: "alternatives",
    react: "/alternative-to",
    effect: "/alternative-to?effect=1",
    selector: "div.mx-auto.max-w-5xl.px-6.pt-36.pb-24",
    waitFor: "h1",
  },
  {
    name: "personas",
    react: "/for",
    effect: "/for?effect=1",
    selector: "div.mx-auto.max-w-5xl.px-6.pt-36.pb-24",
    waitFor: "h1",
  },
  {
    name: "use-cases",
    react: "/use-cases",
    effect: "/use-cases?effect=1",
    selector: "main#main-content",
    waitFor: "text=See what's Possible",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "marketplace",
    react: "/marketplace",
    effect: "/marketplace?effect=1",
    selector: "div.relative.z-1.mx-auto.mt-10.max-w-7xl.px-6",
    waitFor: "text=All integrations",
  },
  {
    name: "compare-activepieces",
    react: "/compare/activepieces",
    effect: "/compare/activepieces?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    maxDiffRatio: 0.005,
  },
  {
    name: "alternative-motion",
    react: "/alternative-to/motion",
    effect: "/alternative-to/motion?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    maxDiffRatio: 0.005,
  },
  {
    name: "marketplace-airtable",
    react: "/marketplace/airtable",
    effect: "/marketplace/airtable?effect=1",
    selector: "div.container",
    waitFor: "h1",
    maxDiffRatio: 0.005,
  },
  {
    name: "use-case-morning",
    react: "/use-cases/morning-briefing",
    effect: "/use-cases/morning-briefing?effect=1",
    selector: "main#main-content",
    waitFor: "text=Morning Briefing",
    scrollPage: true,
    maxDiffRatio: 0.005,
  },
  {
    name: "persona-consultants",
    react: "/for/consultants",
    effect: "/for/consultants?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    maxDiffRatio: 0.005,
  },
  {
    name: "pricing",
    react: "/pricing",
    effect: "/pricing?effect=1",
    selector: "div.relative.flex.min-h-screen.w-full.flex-col.items-center.justify-center",
    waitFor: "text=Current Plan",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "contact",
    react: "/contact",
    effect: "/contact?effect=1",
    selector: "div.flex.min-h-screen.w-full.flex-col.items-center.justify-center.bg-linear-to-b.from-zinc-900.to-black",
    waitFor: "text=Send us a message",
    maxDiffRatio: 0.005,
  },
  {
    name: "ai-assistant-like-jarvis",
    react: "/ai-assistant-like-jarvis",
    effect: "/ai-assistant-like-jarvis?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "ai-assistant-that-can-see-your-screen",
    react: "/ai-assistant-that-can-see-your-screen",
    effect: "/ai-assistant-that-can-see-your-screen?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "ai-assistant-that-uses-your-computer",
    react: "/ai-assistant-that-uses-your-computer",
    effect: "/ai-assistant-that-uses-your-computer?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "ai-assistant-whatsapp-telegram-imessage",
    react: "/ai-assistant-whatsapp-telegram-imessage",
    effect: "/ai-assistant-whatsapp-telegram-imessage?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "ai-assistant-with-memory",
    react: "/ai-assistant-with-memory",
    effect: "/ai-assistant-with-memory?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "how-to-use-ai-as-a-personal-assistant",
    react: "/how-to-use-ai-as-a-personal-assistant",
    effect: "/how-to-use-ai-as-a-personal-assistant?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "best-ai-assistant",
    react: "/best-ai-assistant",
    effect: "/best-ai-assistant?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "best-ai-calendar-assistant",
    react: "/best-ai-calendar-assistant",
    effect: "/best-ai-calendar-assistant?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "best-ai-email-assistant",
    react: "/best-ai-email-assistant",
    effect: "/best-ai-email-assistant?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "best-ai-executive-assistant",
    react: "/best-ai-executive-assistant",
    effect: "/best-ai-executive-assistant?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "ai-chief-of-staff",
    react: "/ai-chief-of-staff",
    effect: "/ai-chief-of-staff?effect=1",
    selector: "main",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "inbox-zero-ai",
    react: "/inbox-zero-ai",
    effect: "/inbox-zero-ai?effect=1",
    selector: "main",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "open-source-ai-assistant",
    react: "/open-source-ai-assistant",
    effect: "/open-source-ai-assistant?effect=1",
    selector: "main",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "learn",
    react: "/learn",
    effect: "/learn?effect=1",
    selector: "div.mx-auto.max-w-5xl.px-6.pt-36.pb-24",
    waitFor: 'a[href^="/learn/"]',
    maxDiffRatio: 0.01,
  },
  {
    name: "learn-page-2",
    react: "/learn/page/2",
    effect: "/learn/page/2?effect=1",
    selector: "div.mx-auto.max-w-5xl.px-6.pt-36.pb-24",
    waitFor: 'a[href^="/learn/"]',
    maxDiffRatio: 0.01,
  },
  {
    name: "learn-category",
    react: "/learn/category/ai-concepts",
    effect: "/learn/category/ai-concepts?effect=1",
    selector: "div.mx-auto.max-w-5xl.px-6.pt-36.pb-24",
    waitFor: 'h1',
    maxDiffRatio: 0.01,
  },
  {
    name: "learn-term",
    react: "/learn/ai-agent",
    effect: "/learn/ai-agent?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: 'h1',
    maxDiffRatio: 0.01,
  },
  {
    name: "automate",
    react: "/automate",
    effect: "/automate?effect=1",
    selector: "div.mx-auto.max-w-5xl.px-6.pt-36.pb-24",
    waitFor: '[id^="letter-"]',
    maxDiffRatio: 0.01,
  },
  {
    name: "automate-page-2",
    react: "/automate/page/2",
    effect: "/automate/page/2?effect=1",
    selector: "div.mx-auto.max-w-5xl.px-6.pt-36.pb-24",
    waitFor: '[id^="letter-"]',
    maxDiffRatio: 0.01,
  },
  {
    name: "automate-combo",
    react: "/automate/airtable-notion",
    effect: "/automate/airtable-notion?effect=1",
    selector: "article.mx-auto.max-w-4xl.px-6.pt-36.pb-24",
    waitFor: 'h1',
    maxDiffRatio: 0.01,
  },
  {
    name: "automate-app",
    react: "/automate/with/gmail",
    effect: "/automate/with/gmail?effect=1",
    selector: "div.mx-auto.max-w-5xl.px-6.pt-36.pb-24",
    waitFor: 'h1',
    maxDiffRatio: 0.01,
  },
  {
    name: "compare-page-2",
    react: "/compare/page/2",
    effect: "/compare/page/2?effect=1",
    selector: "div.mx-auto.max-w-5xl.px-6.pt-36.pb-24",
    waitFor: 'h1',
    maxDiffRatio: 0.01,
  },
  {
    name: "compare-category",
    react: "/compare/category/ai-assistants",
    effect: "/compare/category/ai-assistants?effect=1",
    selector: "div.mx-auto.max-w-5xl.px-6.pt-36.pb-24",
    waitFor: 'h1',
    maxDiffRatio: 0.01,
  },
  {
    name: "marketplace-page-2",
    react: "/marketplace/page/2",
    effect: "/marketplace/page/2?effect=1",
    selector: "div.relative.z-1.mx-auto.mt-10.max-w-7xl.px-6",
    waitFor: 'text=All integrations',
    maxDiffRatio: 0.01,
  },

  {
    name: "live-code",
    react: "/live/sample-code",
    effect: "/live/sample-code?effect=1",
    selector: "div.flex.h-dvh.flex-col.bg-zinc-950.text-zinc-200",
    waitFor: 'text=Session ended',
    maxDiffRatio: 0.01,
  },


  {
    name: "connect",
    react: "/connect",
    effect: "/connect?effect=1",
    selector: "div.flex.min-h-screen.items-center.justify-center.bg-black.p-4",
    waitFor: 'text=Connect your integration',
    maxDiffRatio: 0.01,
  },



  {
    name: "approve-device",
    react: "/settings/devices/approve",
    effect: "/settings/devices/approve?effect=1",
    selector: "div.mx-auto.flex.w-full.max-w-lg.flex-col.px-6.py-16",
    waitFor: "h1",
    scrollPage: false,
    maxDiffRatio: 0.01,
  },
  {
    name: "link-platform",
    react: "/auth/link-platform",
    effect: "/auth/link-platform?effect=1",
    selector: "div.flex.h-full.items-center.justify-center.p-4",
    waitFor: "text=Invalid or expired link. Request a new one from your bot with /auth.",
    scrollPage: false,
    maxDiffRatio: 0.01,
  },

  {
    name: "cli",
    react: "/cli",
    effect: "/cli?effect=1",
    selector: "main#main-content",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "bots",
    react: "/bots",
    effect: "/bots?effect=1",
    selector: "main#main-content",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "brand",
    react: "/brand",
    effect: "/brand?effect=1",
    selector: "main#main-content",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },



  {
    name: "blog-desktop",
    react: "/blog/desktop",
    effect: "/blog/desktop?effect=1",
    selector: "div.min-h-screen.w-full.pt-28",
    waitFor: "h1",
    scrollPage: false,
  },
  {
    name: "feature-email",
    react: "/features/email",
    effect: "/features/email?effect=1",
    selector: "div.w-full.min-h-screen",
    waitFor: "text=Draft reply ready to send",
    scrollPage: true,
  },
  {
    name: "file-icons",
    react: "/file-icons",
    effect: "/file-icons?effect=1",
    selector: "main.min-h-screen.bg-zinc-900.px-10.py-12.text-zinc-100",
    waitFor: "h1",
    scrollPage: false,
  },
  {
    name: "home",
    react: "/",
    effect: "/?effect=1",
    selector: "main#main-content",
    waitFor: "h1",
    scrollPage: true,
    maxDiffRatio: 0.005,
  },
  {
    name: "dashboard",
    react: "/dashboard",
    effect: "/dashboard?effect=1",
    selector: "div.flex.flex-col.p-6.pt-0.min-h-screen.h-fit.overflow-y-scroll.outline-none",
    waitFor: "h1",
    maxDiffRatio: 0.01,
  },
  {
    name: "download",
    react: "/download",
    effect: "/download?effect=1",
    selector: "main#main-content",
    waitFor: "text=Download GAIA",
    scrollPage: true,
    maxDiffRatio: 0.01,
  },
  {
    name: "blog-create",
    react: "/blog/create",
    effect: "/blog/create?effect=1",
    selector: "div.container.mx-auto.max-w-4xl.px-4.py-8",
    waitFor: "text=Create New Blog Post",
    settleMs: 5000,
    maxDiffRatio: 0.01,
  },
  {
    name: "privacy",
    react: "/privacy",
    effect: "/privacy?effect=1",
    selector: ".privacy-policy",
    waitFor: "text=Privacy Policy",
    maxDiffRatio: 0.01,
  },
  {
    name: "terms",
    react: "/terms",
    effect: "/terms?effect=1",
    selector: ".privacy-policy",
    waitFor: "text=Terms of Service Agreement",
    maxDiffRatio: 0.01,
  },
  {
    name: "faq",
    react: "/faq",
    effect: "/faq?effect=1",
    selector: "div.flex.min-h-screen.w-screen.justify-center.py-28.pt-40",
    waitFor: "h1",
    maxDiffRatio: 0.01,
  },
  {
    name: "manifesto",
    react: "/manifesto",
    effect: "/manifesto?effect=1",
    selector: "div.flex.min-h-screen.w-screen.justify-center.bg-black.px-6.py-28",
    waitFor: "h1",
    maxDiffRatio: 0.005,
  },
  {
    name: "thanks",
    react: "/thanks",
    effect: "/thanks?effect=1",
    selector: "div.flex.min-h-screen.w-screen.bg-black",
    waitFor: "text=Tools We Love",
    maxDiffRatio: 0.005,
  },
  {
    name: "integrations",
    react: "/integrations",
    effect: "/integrations?effect=1",
    selector: "div.flex-1.overflow-y-auto.pb-20",
    waitFor: "text=AgentMail",
  },
  {
    name: "workflows",
    react: "/workflows",
    effect: "/workflows?effect=1",
    selector: "div.space-y-8.overflow-y-auto.p-4",
    waitFor: "text=Explore",
  },
  {
    name: "settings-account",
    react: "/settings/account",
    effect: "/settings/account?effect=1",
    selector: "div.flex-1.overflow-y-auto > div.flex.w-full.justify-center.p-6",
    waitFor: 'section[aria-label="Profile"]',
  },
];

const ROUTES = process.env.VISUAL_ROUTE
  ? ALL_ROUTES.filter((route) => route.name === process.env.VISUAL_ROUTE)
  : ALL_ROUTES;

const json = (url, init) =>
  fetch(url, {
    ...init,
    headers: {
      "content-type": "application/json",
      "x-dev-user": DEV_USER,
      ...(init?.headers ?? {}),
    },
  });

async function seed() {
  // Keep the user/session stable: deleting and re-minting it produced empty
  // pages and detached the demo data. The stack bootstrap owns user creation.
  const me = await json(`${API}/user/me`);
  if (!me.ok) {
    throw new Error(
      `no dev user session for ${DEV_USER}: ${me.status}. Start the stack with DEV_USER set.`,
    );
  }

  for (const completed of ["false", "true"]) {
    const listed = await json(`${API}/todos?completed=${completed}&per_page=100`);
    if (!listed.ok) continue;
    const body = await listed.json();
    for (const todo of body.data ?? []) {
      await json(`${API}/todos/${todo.id}`, { method: "DELETE" }).catch(
        () => undefined,
      );
    }
  }

  const now = Date.now();
  const fixtures = [
    { title: "Sample todo 1" },
    { title: "Sample todo 2" },
    { title: "Sample todo 3" },
    { title: "Sample todo 4" },
    { title: "Sample todo 5" },
    {
      title: "Metadata fixture",
      description: "A row with every metadata chip",
      priority: "high",
      due_date: new Date(now + 2 * 86_400_000).toISOString(),
      scheduled_at: new Date(now + 2 * 86_400_000).toISOString(),
      labels: ["work"],
    },
    {
      title: "Today fixture",
      priority: "medium",
      due_date: new Date(now + 3_600_000).toISOString(),
      labels: ["work"],
    },
    { title: "Completed fixture", completed: true, priority: "low" },
  ];

  for (const fixture of fixtures) {
    const { completed, ...create } = fixture;
    const response = await json(`${API}/todos`, {
      method: "POST",
      body: JSON.stringify(create),
    });
    if (!response.ok) {
      throw new Error(
        `todo fixture failed: ${response.status} ${await response.text()}`,
      );
    }
    if (completed === true) {
      const todo = await response.json();
      const update = await json(`${API}/todos/${todo.id}`, {
        method: "PUT",
        body: JSON.stringify({ completed: true }),
      });
      if (!update.ok) {
        throw new Error(
          `todo fixture complete failed: ${update.status} ${await update.text()}`,
        );
      }
    }
  }
}

const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "mobile", width: 390, height: 844 },
];

async function capture(context, url, selector, waitFor, viewport, options = {}) {
  const page = await context.newPage();
  if (options.deterministicRandom === true) {
    await page.addInitScript(() => {
      Math.random = () => 0.42;
    });
  }
  await page.goto(`${BASE_URL}${url}`, {
    waitUntil: "domcontentloaded",
    timeout: 60_000,
  });
  // The Next dev-tools overlay is not product UI and appears at small widths.
  await page.addStyleTag({
    content: "nextjs-portal { display: none !important; }",
  });
  await page
    .locator(waitFor)
    .first()
    .waitFor({ state: "visible", timeout: 60_000 });
  if (url.includes("effect=1")) {
    const root = page.locator("[data-effect-ui-root]").first();
    await root.waitFor({ state: "visible", timeout: 60_000 });
    const text = ((await root.textContent()) ?? "").trim();
    if (text === "") {
      throw new Error(`${url}: Effect root mounted empty`);
    }
  }
  // Polling routes (releases, notifications) never reach networkidle; settle
  // for a short window instead of hanging on it.
  await page.waitForLoadState("networkidle", { timeout: 5_000 }).catch(() => {});
  await page.evaluate(() => document.fonts.ready);
  if (options.scrollPage === true) {
    const height = await page.evaluate(
      () => document.documentElement.scrollHeight,
    );
    for (let y = 0; y < height; y += 700) {
      await page.evaluate((top) => window.scrollTo(0, top), y);
      await page.waitForTimeout(80);
    }
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(300);
  }
  // The route chunks and the app shell use short fades. Finish every animation
  // so both captures are of the settled UI.
  await page.evaluate(() =>
    document.getAnimations().forEach((animation) => {
      try {
        animation.finish();
      } catch {
        // Infinite spinners cannot be finished; they are only in loading states.
      }
    }),
  );
  await page.waitForTimeout(250);
  if (options.settleMs) await page.waitForTimeout(options.settleMs);
  // API order is not deterministic. Normalize row order by title so this gate
  // measures styling, not Mongo's return order.
  await page.evaluate(() => {
    const rows = [...document.querySelectorAll("[data-index]")];
    const parent = rows[0]?.parentElement;
    if (!parent) return;
    rows.sort((a, b) => (a.textContent ?? "").localeCompare(b.textContent ?? ""));
    let top = 16;
    for (const row of rows) {
      parent.appendChild(row);
      row.style.transform = "none";
      row.style.top = `${top}px`;
      top += row.getBoundingClientRect().height;
    }
  });
  const box = await page.locator(selector).first().boundingBox();
  if (!box) throw new Error(`no bounding box for ${selector} at ${url}`);
  const png = await page.screenshot({
    clip: {
      x: Math.floor(box.x),
      y: Math.floor(box.y),
      width: Math.ceil(box.width),
      height: Math.ceil(box.height),
    },
  });
  await page.close();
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
  const pixels = a.info.width * a.info.height;
  return {
    ratio: different / pixels,
    different,
    pixels,
    diff,
    width: a.info.width,
    height: a.info.height,
  };
}

await mkdir(OUT, { recursive: true });

const browser = await chromium.launch();
await seed();
let failed = false;
for (const route of ROUTES) {
  for (const viewport of VIEWPORTS) {
    const label = `${route.name}-${viewport.name}`;
    const context = await browser.newContext({
      viewport: { width: viewport.width, height: viewport.height },
      reducedMotion: "reduce",
      colorScheme: "dark",
      timezoneId: "UTC",
    });
    await context.addCookies([
      {
        name: "dev_bypass_user",
        value: DEV_USER,
        domain: "localhost",
        path: "/",
      },
    ]);
    const react = await capture(
      context,
      route.react,
      route.selector,
      route.waitFor,
      viewport,
      route,
    );
    const effect = await capture(
      context,
      route.effect,
      route.selector,
      route.waitFor,
      viewport,
      route,
    );
    await context.close();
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
      `${label}: ${percent}% different${
        result.note ? ` (${result.note})` : ""
      }${
        result.different !== undefined
          ? ` — ${result.different}/${result.pixels} pixels`
          : ""
      }`,
    );
    const limit = route.maxDiffRatio ?? MAX_DIFF_RATIO;
    if (result.ratio > limit) failed = true;
  }
}
await browser.close();

if (failed) {
  console.error(`visual parity failed: > ${(MAX_DIFF_RATIO * 100).toFixed(2)}%`);
  process.exit(1);
}
console.log("visual parity passed");

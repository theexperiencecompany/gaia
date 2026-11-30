/**
 * Visual parity for the chat routes: `/c` and `/c/[id]`, React vs Effect UI.
 *
 * Usage (from apps/web):
 *   WEB_PORT=3740 API_PORT=8740 DEV_USER=effect-ui@gaia.local \
 *     node scripts/effect-ui/chat-parity.mjs
 *
 * Writes `.context/proofs/effect-ui-chat/<name>-{react,effect,diff}.png`.
 * Exit code 1 when a diff ratio exceeds MAX_DIFF_RATIO (default 0.002).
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
  process.env.PROOF_DIR ?? "../../.context/proofs/effect-ui-chat",
);
const MAX_DIFF_RATIO = Number(process.env.MAX_DIFF_RATIO ?? "0.002");
const DEV_USER = process.env.DEV_USER ?? "effect-ui-chat@gaia.local";
const CONVERSATION_TITLE = "Effect UI transcript fixture";
const RUN_ID = Date.now();
const CONVERSATION_ID = `effect-ui-transcript-${RUN_ID}`;
const EMPTY_CONVERSATION_ID = `effect-ui-empty-${RUN_ID}`;

const json = (url, init) =>
  fetch(url, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
  });

const MESSAGES = [
  {
    type: "user",
    response: "What can you actually do for me?",
    date: "2026-11-30T09:14:02.000Z",
  },
  {
    type: "bot",
    response: [
      "I'm GAIA, your personal AI assistant. Here's the short version.",
      "",
      "**I can own the busywork**: email triage, calendar wrangling, todos, and research.",
      "",
      "- Watch your inbox and flag what needs a reply",
      "- Keep a todo list in sync with deadlines",
      "- Draft and send messages for you",
      "",
      "```bash",
      "gaia ask \"summarize my unread email\"",
      "```",
      "",
      "Where should we start?",
    ].join("\n"),
    date: "2026-11-30T09:14:07.000Z",
  },
  {
    type: "user",
    response: "Help me plan my day",
    date: "2026-11-30T09:15:11.000Z",
  },
  {
    type: "bot",
    response: [
      "Here's a plan that fits between your 10:00 standup and 15:00 review.",
      "",
      "1. **09:30** Clear the three replies waiting on you",
      "2. **10:00** Standup",
      "3. **11:00** Deep work: the migration checklist",
      "4. **14:00** Prep the review notes",
      "",
      "> Two hours of uninterrupted focus is the only block that matters today.",
      "",
      "I'll add these to your todos so they show up on the timeline.",
    ].join("\n"),
    date: "2026-11-30T09:15:18.000Z",
  },
];

async function seed() {
  const mint = await json(`${API}/dev/users`, {
    method: "POST",
    body: JSON.stringify({ email: DEV_USER, name: "Dev User" }),
  });
  if (!mint.ok) throw new Error(`mint failed: ${mint.status} ${await mint.text()}`);
  const seeded = await json(`${API}/dev/seed`, {
    method: "POST",
    body: JSON.stringify({ email: DEV_USER, todos: 0, conversations: 0, pro: true }),
  });
  if (!seeded.ok) throw new Error(`seed failed: ${seeded.status} ${await seeded.text()}`);

  const transcript = await createFixtureConversation();
  const empty = await createFixtureConversation(false);
  return { transcript, empty };
}

async function createFixtureConversation(withMessages = true) {
  const conversationId = withMessages
    ? `${CONVERSATION_ID}-${Date.now()}`
    : `${EMPTY_CONVERSATION_ID}-${Date.now()}`;
  const created = await json(`${API}/conversations`, {
    method: "POST",
    headers: { "x-dev-user": DEV_USER },
    body: JSON.stringify({
      conversation_id: conversationId,
      description: CONVERSATION_TITLE,
    }),
  });
  if (!created.ok) {
    throw new Error(`conversation failed: ${created.status} ${await created.text()}`);
  }
  const conversation = await created.json();
  const id =
    conversation.conversation_id ?? conversation.id ?? conversation._id;
  if (!id) throw new Error(`conversation has no id: ${JSON.stringify(conversation)}`);

  if (!withMessages) {
    return id;
  }

  const written = await json(`${API}/conversations/${id}/messages`, {
    method: "PUT",
    headers: { "x-dev-user": DEV_USER },
    body: JSON.stringify({
      conversation_id: id,
      messages: MESSAGES.map((message, index) => ({
        ...message,
        message_id: `fixture-${index + 1}`,
      })),
    }),
  });
  if (!written.ok) {
    throw new Error(`messages failed: ${written.status} ${await written.text()}`);
  }

  const check = await json(`${API}/conversations/${id}`, {
    headers: { "x-dev-user": DEV_USER },
  });
  if (!check.ok) {
    throw new Error(
      `fixture conversation unreadable: ${check.status} ${await check.text()}`,
    );
  }
  return id;
}

const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "mobile", width: 390, height: 844 },
];

async function capture(browser, url, viewport, options) {
  console.error(`capture ${url} ${viewport.name}`);
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    reducedMotion: "reduce",
    colorScheme: "dark",
    timezoneId: "UTC",
    // The API's dev bypass reads X-Dev-User on every request; set it here so
    // the fixture user is isolated from any other harness on this API.
    extraHTTPHeaders: { "X-Dev-User": DEV_USER },
  });
  const page = await context.newPage();
  page.on("console", (message) => {
    const text = message.text();
    if (message.type() !== "error") return;
    // Resource and third-party noise, not the page under test.
    if (
      text.includes("Failed to load resource") ||
      text.includes("/api/v1/desktop/releases") ||
      text.includes("devicon")
    ) {
      return;
    }
    console.error(`  console ${text.slice(0, 300)}`);
  });
  page.on("pageerror", (error) => console.error(`  pageerror ${error.message.slice(0, 300)}`));
  // Pin the landing's cosmetic randomness (greeting, prompt shuffle) without
  // replacing Math.random: the app itself draws ids and animation seeds from
  // it, and a constant there wedges the renderer.
  if (options.holdConversation === true) {
    // Long enough that the capture happens inside the loading window, short
    // enough that a never-settling fetch cannot wedge the runtime. React loads
    // the transcript through batch-sync and the Effect port through
    // GET /conversations/{id}; both are delayed.
    await page.route("**/api/v1/conversations/**", async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 20_000));
      await route.continue();
    });
  }
  await page.addInitScript(
    ({ seeded }) => {
      if (seeded) {
        window.sessionStorage.setItem(
          "gaia.chat.fixture",
          JSON.stringify({ hour: 9, random: 0.42 }),
        );
      }
    },
    { seeded: options.seededRandom !== false },
  );
  await page.goto(`${BASE_URL}${url}`, {
    waitUntil: "domcontentloaded",
    timeout: 120_000,
  });
  console.error(`  dom ${url}`);
  await page.addStyleTag({
    content: "nextjs-portal { display: none !important; }",
  });
  await page.locator("main").first().waitFor({ state: "visible", timeout: 60_000 });
  try {
    for (const selector of [options.waitFor].flat()) {
      await page.locator(selector).first().waitFor({
        state: "visible",
        timeout: 60_000,
      });
    }
  } catch (error) {
    console.error(
      `  missing ${String(options.waitFor)} at ${url}: ${(await page.locator("body").innerText()).slice(0, 400).replace(/\n/g, " | ")}`,
    );
    await page.screenshot({ path: path.join(OUT, "debug-loading-failure.png") }).catch(() => undefined);
    throw error;
  }
  console.error(`  waitFor ${url}`);
  await page.waitForLoadState("networkidle", { timeout: 5_000 }).catch(() => {});
  await page.evaluate(() => document.fonts.ready);
  console.error(`  fonts ${url}`);
  await page.evaluate(() =>
    document.getAnimations().forEach((animation) => {
      try {
        animation.finish();
      } catch {
        // Infinite spinners cannot be finished.
      }
    }),
  );
  await page.waitForTimeout(options.settleMs ?? 400);
  console.error(`  settle ${url}`);
  const box = await page.locator(options.selector).first().boundingBox();
  if (!box) throw new Error(`no bounding box for ${options.selector} at ${url}`);
  const png = await page.screenshot({
    clip: {
      x: Math.floor(box.x),
      y: Math.floor(box.y),
      width: Math.ceil(box.width),
      height: Math.ceil(box.height),
    },
  });
  console.error(`  shot ${url}`);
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

let fixture = await seed();
console.error(`fixture conversations: ${fixture.transcript} ${fixture.empty}`);
if (process.argv.includes("--seed-only")) {
  console.log(fixture.transcript);
  process.exit(0);
}

const browser = await chromium.launch();
let failed = false;

const routesFor = (fixture) => [
  {
    name: "chat-landing",
    react: "/c",
    effect: "/c?effect=1",
    selector: "#main-content",
    waitFor: [
      "text=Fresh day, fresh possibilities, Dev",
      "text=Connect your tools to GAIA",
    ],
  },
  {
    name: "chat-transcript",
    react: `/c/${fixture.transcript}`,
    effect: `/c/${fixture.transcript}?effect=1`,
    selector: "#main-content",
    waitFor: "text=add these to your todos",
  },
  {
    name: "chat-empty",
    react: `/c/${fixture.empty}`,
    effect: `/c/${fixture.empty}?effect=1`,
    selector: "#main-content",
    waitFor: [
      "text=Fresh day, fresh possibilities, Dev",
      "text=Connect your tools to GAIA",
    ],
  },
  {
    name: "chat-not-found",
    react: "/c/effect-ui-unknown-conversation",
    effect: "/c/effect-ui-unknown-conversation?effect=1",
    selector: "#main-content",
    waitFor: [
      "text=Fresh day, fresh possibilities, Dev",
      "text=Connect your tools to GAIA",
    ],
  },
  {
    name: "chat-loading",
    react: `/c/${fixture.transcript}`,
    effect: `/c/${fixture.transcript}?effect=1`,
    selector: "#main-content",
    waitFor: [
      "text=Fresh day, fresh possibilities, Dev",
      "text=Connect your tools to GAIA",
    ],
    // The loading window must outlast the shell's own images and widget.
    holdConversation: true,
    settleMs: 3000,
  },
];

/**
 * The API is shared with other harnesses and a concurrent cleanup can delete
 * the fixture user mid-run, so a missing conversation re-seeds and retries once.
 */
const capturePair = async (route, viewport) => {
  const react = await capture(browser, route.react, viewport, {
    seededRandom: true,
    waitFor: route.waitFor,
    selector: route.selector,
    holdConversation: route.holdConversation,
    settleMs: route.settleMs,
  }).catch(async (error) => {
    console.error(`  react retry after: ${error.message.split("\n")[0]}`);
    fixture = await seed();
    const retried = routesFor(fixture).find((it) => it.name === route.name);
    return capture(browser, retried.react, viewport, {
      seededRandom: true,
      waitFor: retried.waitFor,
      selector: retried.selector,
      holdConversation: retried.holdConversation,
      settleMs: retried.settleMs,
    });
  });
  const effect = await capture(browser, route.effect, viewport, {
    seededRandom: true,
    waitFor: route.waitFor,
    selector: route.selector,
    holdConversation: route.holdConversation,
    settleMs: route.settleMs,
  }).catch(async (error) => {
    console.error(`  effect retry after: ${error.message.split("\n")[0]}`);
    fixture = await seed();
    const retried = routesFor(fixture).find((it) => it.name === route.name);
    return capture(browser, retried.effect, viewport, {
      seededRandom: true,
      waitFor: retried.waitFor,
      selector: retried.selector,
      holdConversation: retried.holdConversation,
      settleMs: retried.settleMs,
    });
  });
  return { react, effect };
};

const ROUTE_NAMES = [
  "chat-landing",
  "chat-transcript",
  "chat-empty",
  "chat-not-found",
  "chat-loading",
].filter(
  (name) => process.env.CHAT_ROUTE === undefined || process.env.CHAT_ROUTE === name,
);

for (const routeName of ROUTE_NAMES) {
  const route = routesFor(fixture).find((it) => it.name === routeName);
  for (const viewport of VIEWPORTS) {
    const label = `${route.name}-${viewport.name}`;
    const { react, effect } = await capturePair(route, viewport);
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
    console.log(
      `${label}: ${(result.ratio * 100).toFixed(3)}% different${
        result.note ? ` (${result.note})` : ""
      }${result.different !== undefined ? ` — ${result.different}/${result.pixels} pixels` : ""}`,
    );
    if (result.ratio > MAX_DIFF_RATIO) failed = true;
  }
}

await browser.close();
if (failed) process.exit(1);
console.log("chat parity passed");

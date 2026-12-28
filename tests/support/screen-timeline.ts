/**
 * Records what the conversation looks like at every DOM change, so a spec can
 * assert on the screen over time and not only on where it ends up.
 *
 * A MutationObserver installed before any app script runs reads the ordered
 * list of conversation items (one per `message-scroller-item`) after every
 * batch of mutations and appends it to the timeline when it changed. The
 * invariants below are the bug class the founder hit by hand: replies landing
 * above their question, messages reordering live, work splitting into two
 * sections, items vanishing, and a reload that shows something else.
 */

import { mkdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import type { Browser, BrowserTab } from "@e2e-dev/web";
import { expect } from "e2e";
import type { View } from "./harness";
import { loadingRow } from "./harness";

export type RenderedItem = {
  id: string;
  /** The server's screen item kind: user, reply, work, notice, workflow_fired, todo_woke. */
  kind: string;
  role: "user" | "bot";
  text: string;
  /** The text of each chat bubble the item shows, in order. */
  bubbles: string[];
};

export type ScreenSnapshot = {
  t: number;
  items: RenderedItem[];
};

declare global {
  interface Window {
    __screenTimeline?: ScreenSnapshot[];
    __e2eErrors?: string[];
  }
}

/**
 * Read the conversation the way a user sees it: every rendered screen item
 * (data-screen-item-id / data-screen-item-kind) in DOM order, skipping items
 * that render no bubble, such as an empty work item.
 */
function readScreen(): RenderedItem[] {
  return [
    ...document.querySelectorAll<HTMLElement>("[data-screen-item-id]"),
  ].flatMap((item): RenderedItem[] => {
    const user = item.querySelector<HTMLElement>(".chat_bubble_container.user");
    const bubble =
      user ?? item.querySelector<HTMLElement>(".chatbubblebot_parent");
    if (!bubble) return [];
    const kind = item.dataset.screenItemKind ?? "";
    return [
      {
        id: item.dataset.screenItemId ?? "",
        kind,
        role: kind === "user" ? "user" : "bot",
        // biome-ignore lint/performance/useDomNodeTextContent: the e2e reads the text as rendered (block line breaks, CSS-hidden text excluded), which textContent does not give
        text: bubble.innerText.trim(),
        bubbles: [
          ...bubble.querySelectorAll<HTMLElement>(".imessage-bubble"),
          // biome-ignore lint/performance/useDomNodeTextContent: the e2e reads the text as rendered (block line breaks, CSS-hidden text excluded), which textContent does not give
        ].map((part) => part.innerText.trim()),
      },
    ];
  });
}

function startRecording(read: () => RenderedItem[]): void {
  const frames: ScreenSnapshot[] = [];
  window.__screenTimeline = frames;
  const started = performance.now();
  let last = "";
  const record = () => {
    const items = read();
    const key = JSON.stringify(items);
    if (key === last) return;
    last = key;
    frames.push({ t: Math.round(performance.now() - started), items });
  };
  const observe = () => {
    new MutationObserver(record).observe(document.documentElement, {
      childList: true,
      subtree: true,
      characterData: true,
    });
    record();
  };
  if (document.documentElement) observe();
  else document.addEventListener("DOMContentLoaded", observe, { once: true });
}

/**
 * What this document logged as an error since its scripts began. The runner
 * has no console/pageerror event, so an init script wraps `console.error` and
 * the window error event, filtering what the sim stack does not run.
 */
function startErrorCapture(): void {
  const errors: string[] = [];
  window.__e2eErrors = errors;
  const tolerated: readonly RegExp[] = [
    /^Failed to load resource: .*\((?:https?:\/\/[^/]+\/ingest\/|http:\/\/localhost:4747\/)/,
    /^\[PostHog\.js\]/,
    /^\[WebSocketManager\] Connection error/,
    /^WebSocket connection error: Error: WebSocket connection failed/,
    /^Failed to load resource: the server responded with a status of 404 .*\/conversations\/[0-9a-f-]{36}\/events\)$/,
    /^\[stream:sse\] connection-error \{message: Conversation [0-9a-f-]{36} does not exist yet\}/,
    /^\[streamRecording\] sink unreachable: TypeError: Failed to fetch/,
    /^Failed to load resource: the server responded with a status of 502 .*\/api\/v1\/desktop\/releases\/latest\)$/,
    /^GET \/api\/v1\/desktop\/releases\/latest failed: ApiError: Could not reach GitHub/,
    /^Failed to resolve latest desktop release ApiError: Could not reach GitHub/,
  ];
  const keep = (text: string) => {
    if (tolerated.some((pattern) => pattern.test(text))) return;
    errors.push(text);
  };
  // Read a console argument the way Playwright renders it: strings as-is, errors by
  // name and message, plain objects as `{key: value}`.
  const render = (value: unknown): string => {
    if (typeof value === "string") return value;
    if (value instanceof Error) return `${value.name}: ${value.message}`;
    if (typeof value === "object" && value !== null) {
      const entries = Object.entries(value).map(
        ([key, nested]) =>
          `${key}: ${typeof nested === "string" ? nested : JSON.stringify(nested)}`,
      );
      return entries.length > 0 ? `{${entries.join(", ")}}` : "{}";
    }
    return String(value);
  };
  const originalError = console.error.bind(console);
  console.error = (...args: unknown[]) => {
    const text = args.map(render).join(" ");
    if (!tolerated.some((pattern) => pattern.test(text))) {
      errors.push(`console.error: ${text}`);
    }
    originalError(...args);
  };
  window.addEventListener("error", (event) => {
    const message = event.error?.message ?? event.message;
    keep(`pageerror: ${message}`);
  });
}

/** A 1x1 transparent PNG, served in place of every image the optimizer would fetch from the internet. */
const BLANK_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);

/** The optimizer's route for an image hosted on another site: a favicon, a release-notes image. */
const REMOTE_OPTIMIZED_IMAGE = /\/_next\/image\?url=https?%3A%2F%2F/;

const prepared = new WeakSet<Browser>();
const errorsInstalled = new WeakSet<Browser>();

/** Install the error recorder on this attempt's documents. */
export async function captureErrors(view: View): Promise<void> {
  if (errorsInstalled.has(view.browser)) return;
  errorsInstalled.add(view.browser);
  await view.browser.addInitScript(`(${startErrorCapture.toString()})()`);
}

/** Record every screen change on this attempt's pages (each document starts a fresh timeline), and every error they raise. */
export async function recordScreen(view: View): Promise<void> {
  await captureErrors(view);
  if (prepared.has(view.browser)) return;
  prepared.add(view.browser);
  // the run must not depend on another site answering: a slow favicon host reads as a page error
  await view.browser.route(REMOTE_OPTIMIZED_IMAGE, (route) =>
    route.fulfill({ contentType: "image/png", body: BLANK_PNG }),
  );
  await view.browser.addInitScript(
    `(${startRecording.toString()})(${readScreen.toString()})`,
  );
}

/** Read `tab`'s screen, or the active tab's when none is named. */
export async function currentScreen(
  view: View,
  tab?: BrowserTab,
): Promise<RenderedItem[]> {
  if (tab) await tab.activate();
  return view.browser.evaluate<RenderedItem[]>(readScreen);
}

/** Read `tab`'s recorded timeline, or the active tab's when none is named. */
export async function timeline(
  view: View,
  tab?: BrowserTab,
): Promise<ScreenSnapshot[]> {
  if (tab) await tab.activate();
  return view.browser.evaluate<ScreenSnapshot[]>(
    () => window.__screenTimeline ?? [],
  );
}

/** What `tab`'s current document raised, or the active tab's when none is named. */
export async function pageErrors(
  view: View,
  tab?: BrowserTab,
): Promise<string[]> {
  if (tab) await tab.activate();
  return view.browser.evaluate(() => window.__e2eErrors ?? []);
}

const summarize = (items: RenderedItem[]): string =>
  items
    .map((i) => `${i.role}:${i.text.split("\n")[0].slice(0, 40)}`)
    .join(" | ");

/** Whether a bubble shown before is gone or no longer starts with what it read: text a streamed reply took back. */
function tookTextBack(before: string[], after: string[]): boolean {
  return before.some((text, index) => !(after[index] ?? "").startsWith(text));
}

/**
 * Every violation of "the screen only grows": an item changing position
 * relative to another, an item vanishing, one id shown twice, or a bubble's
 * text taken back (each bubble only ever grows at its end).
 */
function timelineViolations(frames: ScreenSnapshot[]): string[] {
  const problems: string[] = [];
  frames.forEach((frame, index) => {
    const ids = frame.items.map((i) => i.id);
    const dupes = ids.filter((id, i) => ids.indexOf(id) !== i);
    if (dupes.length > 0) {
      problems.push(
        `t=${frame.t} duplicate items ${dupes.join(",")}: ${summarize(frame.items)}`,
      );
    }
    if (index === 0) return;
    const before = frames[index - 1];
    const now = new Set(ids);
    const gone = before.items.filter((i) => !now.has(i.id));
    if (gone.length > 0) {
      problems.push(
        `t=${frame.t} vanished ${summarize(gone)}\n  before: ${summarize(before.items)}\n  after:  ${summarize(frame.items)}`,
      );
    }
    for (const item of frame.items) {
      const was = before.items.find((i) => i.id === item.id);
      if (was && tookTextBack(was.bubbles, item.bubbles)) {
        problems.push(
          `t=${frame.t} ${item.kind} ${item.id} took text back\n  before: ${JSON.stringify(was.bubbles)}\n  after:  ${JSON.stringify(item.bubbles)}`,
        );
      }
    }
    const kept = before.items.map((i) => i.id).filter((id) => now.has(id));
    const keptNow = ids.filter((id) => kept.includes(id));
    if (kept.join() !== keptNow.join()) {
      problems.push(
        `t=${frame.t} reordered\n  before: ${summarize(before.items)}\n  after:  ${summarize(frame.items)}`,
      );
    }
  });
  return problems;
}

let timelineFiles = 0;

/** Assert the page's timeline so far never reordered, dropped, duplicated or shrank an item, and the page raised no error. */
export async function expectScreenOnlyGrew(
  view: View,
  tab?: BrowserTab,
): Promise<ScreenSnapshot[]> {
  const frames = await timeline(view, tab);
  timelineFiles += 1;
  const dir = resolve(".e2e/timelines");
  mkdirSync(dir, { recursive: true });
  const path = resolve(
    dir,
    `screen-timeline-${Date.now()}-${process.pid}-${timelineFiles}.json`,
  );
  writeFileSync(path, JSON.stringify(frames, null, 1));
  // biome-ignore lint/suspicious/noConsole: the run must say where it saved the timeline
  console.log(`screen timeline: ${path}`);
  expect(frames.length, "the recorder saw the conversation").toBeGreaterThan(0);
  expect(timelineViolations(frames)).toEqual([]);
  expect(await pageErrors(view, tab), "the page raised no error").toEqual([]);
  return frames;
}

/** Lines across bot items that read exactly `text`: a tool card's title or a reply. */
export function botLinesReading(items: RenderedItem[], text: string): number {
  return items
    .filter((i) => i.role === "bot")
    .flatMap((i) => i.text.split("\n"))
    .filter((line) => line.trim() === text).length;
}

/** "Used N tools" headers on screen: one per piece of work, never two for one work. */
export function toolSections(items: RenderedItem[]): number {
  return items
    .filter((i) => i.role === "bot")
    .flatMap((i) => i.text.split("\n"))
    .filter((line) => /^Used \d+ tools?$/.test(line.trim())).length;
}

/** Wait until the screen has stopped changing, a tool list closing on its answer included; returns it. */
export async function stillScreen(
  view: View,
  timeoutMs: number,
): Promise<RenderedItem[]> {
  // Empty, so the first reading never counts: the poll takes it at once, before anything had time to change.
  let previous = "";
  await expect
    .poll(
      async () => {
        const now = JSON.stringify(await currentScreen(view));
        const same = now === previous;
        previous = now;
        return same;
      },
      { timeout: timeoutMs, intervals: [1_500] },
    )
    .toBe(true);
  return currentScreen(view);
}

/**
 * Wait until a bot line reads `lastLine`, no loading row is shown, and the
 * screen stops changing; returns it.
 */
export async function settledScreen(
  view: View,
  lastLine: string,
  timeoutMs: number,
): Promise<RenderedItem[]> {
  await expect
    .poll(async () => botLinesReading(await currentScreen(view), lastLine), {
      timeout: timeoutMs,
    })
    .toBeGreaterThan(0);
  await expect(loadingRow(view)).toHaveCount(0, {
    timeout: timeoutMs,
  });
  return stillScreen(view, timeoutMs);
}

/**
 * The live screen, then the same conversation reloaded: they must match item
 * for item, and the reload's own timeline must only grow too.
 */
export async function expectReloadMatches(
  view: View,
  live: RenderedItem[],
  timeoutMs: number,
): Promise<void> {
  await view.browser.reload();
  await expect
    .poll(async () => currentScreen(view), { timeout: timeoutMs })
    .toEqual(live);
  await expectScreenOnlyGrew(view);
}

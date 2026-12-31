/**
 * A browser run on a chat platform, rendered from its work item's cards: one photo
 * per browser that each new step there replaces in place under the caption the API wrote for it, a note
 * shown on the session card, and the recap link once the run ends. A platform that
 * can change nothing it sent shows no steps: a message per step floods the chat.
 *
 * Shown in the requester's own chat, even for a run asked for in a group: the link
 * drives their browser and a step photo can show a signed-in page. The step is
 * answered in the chat that asked; the API's ask says where.
 */

import type { ToolTimeline } from "../../api/generated";
import type {
  BrowserHandoffSnapshot,
  BrowserStepSnapshot,
  BrowserTaskSnapshot,
} from "../../conversation/browser-cards.types";
import { joinMeta, urlHost } from "../cards/builders/card-parts";
import { retryAfterMs } from "../utils/delivery-errors";
import {
  classifyBotFailure,
  isChatGone,
  isTransientBotFailure,
} from "../utils/failure-reasons";
import { createBotLogger, sanitizeErrorForLog } from "../utils/logger";
import type { PrivateSurface, SentPhoto } from "./follower.types";

const logger = createBotLogger("shared", "browser-progress");

/** The tool_name of a browser run's cards. */
export const BROWSER_CARD_TOOL = "browser_task_data";
const CARD_KINDS: ReadonlySet<string> = new Set([
  "session",
  "step",
  "handoff",
  "result",
]);
const BLANK_TAB_PREFIX = "about:";
const NEW_TAB_URL = "chrome://newtab/";

const isSnapshot = (data: unknown): data is BrowserTaskSnapshot =>
  typeof data === "object" &&
  data !== null &&
  "kind" in data &&
  typeof data.kind === "string" &&
  CARD_KINDS.has(data.kind);

/** One browser of a run: the key of its card, and its snapshots in the order the run emitted them. */
export interface BrowserRun {
  key: string;
  cards: BrowserTaskSnapshot[];
}

/** The browsers in a work item's timeline: a run may drive several, each a card of its own. */
export const browserRuns = (timeline: ToolTimeline): BrowserRun[] =>
  timeline.cards.flatMap(({ key, card }) => {
    if (card.tool_name !== BROWSER_CARD_TOOL) return [];
    const data: unknown[] = Array.isArray(card.data) ? card.data : [card.data];
    return [{ key, cards: data.filter(isSnapshot) }];
  });

/** The key of a run's first browser card; a later browser's adds its session. */
const FIRST_BROWSER_KEY = `grouped-${BROWSER_CARD_TOOL}`;

/** How many of a browser's cards the client was shown; a server that counts by tool alone knows of one browser. */
export const heldBrowserCards = (
  held: Readonly<Record<string, number>>,
  key: string,
): number =>
  held[key] ??
  (key === FIRST_BROWSER_KEY ? held[BROWSER_CARD_TOOL] : undefined) ??
  0;

/** Whether any of a run's browsers is still open: it showed cards and none of them is its result yet. */
export const browserStillOpen = (runs: readonly BrowserRun[]): boolean =>
  runs.some(
    ({ cards }) =>
      cards.length > 0 && cards.every((card) => card.kind !== "result"),
  );

const isBlankTab = (url: string | null | undefined): boolean =>
  !url || url.startsWith(BLANK_TAB_PREFIX) || url === NEW_TAB_URL;

/** What the live photo shows: a step's screenshot, its caption, and the page it is on. */
interface PhotoFrame {
  url: string;
  caption: string;
  page: string | undefined;
}

/** The page a step is on, as "title · site". */
const pageLine = ({ url, title }: BrowserStepSnapshot): string | undefined =>
  joinMeta([title?.trim(), url && URL.canParse(url) ? urlHost(url) : null]);

/** How the follower that owns a run paces it and sends its lines. */
export interface BrowserProgressOptions {
  /** Sends lines to the requester the way the follower sends a notice: rendered for the platform. */
  notify: (bubbles: string[]) => Promise<void>;
  /** Runs a platform call after the ones the follower already queued. */
  enqueue: (call: () => Promise<void>) => Promise<void>;
  /** The least time between two edits of the photo. */
  editIntervalMs: number;
}

/** One browser's progress on the platform: what it already showed, so a card arrives once. */
export class BrowserProgress {
  /** How many of the run's cards were rendered or were history when the follow opened. */
  private seen = 0;
  /** The page and frame of the last step shown; the same again shows nothing. */
  private lastFrame: string | null = null;
  /** The message each step is swapped into; null until one is posted, and after a hand-off. */
  private photo: SentPhoto | null = null;
  /** The newest screenshot, kept for a step that has only a caption. */
  private screenshot: string | null = null;
  /** The page the newest screenshot shows. */
  private page: string | undefined;
  /** The newest step not on the platform yet. */
  private pending: PhotoFrame | null = null;
  private nextEditAt = 0;
  /** Until then the platform refuses every edit: a rate limit it named. */
  private refusedUntil = 0;
  private editTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly requester: PrivateSurface,
    private readonly options: BrowserProgressOptions,
  ) {}

  /** Take the run's first count cards as already delivered. */
  skip(count: number): void {
    this.seen = count;
  }

  /** Render the cards past the ones already shown; ended work waits for no later edit. */
  async render(
    cards: readonly BrowserTaskSnapshot[],
    ended: boolean,
  ): Promise<void> {
    const fresh = cards.slice(this.seen);
    this.seen = cards.length;
    for (const card of fresh) await this.renderCard(card);
    if (ended || Date.now() >= this.nextEditAt) await this.showPending();
    else this.scheduleEdit();
  }

  /** Drop the edit still waiting for its turn. */
  stop(): void {
    if (this.editTimer) clearTimeout(this.editTimer);
    this.editTimer = null;
  }

  private async renderCard(card: BrowserTaskSnapshot): Promise<void> {
    switch (card.kind) {
      case "session":
        if (card.detail) await this.options.notify([card.detail]);
        return;
      case "step":
        this.step(card);
        return;
      case "handoff":
        await this.handoff(card);
        return;
      case "result":
        await this.showPending();
        // The recap is its link alone: the chat app shows it, and nothing is worded around it.
        if (card.replay_url) await this.options.notify([card.replay_url]);
        return;
      default: {
        const unhandled: never = card;
        return unhandled;
      }
    }
  }

  private step(step: BrowserStepSnapshot): void {
    // The pre-navigation blank tab has no photo worth showing, but its goal still says where the run is headed.
    const blank = isBlankTab(step.url);
    const frame =
      !blank && step.frame_digest ? `${step.url} ${step.frame_digest}` : null;
    if (frame !== null && frame === this.lastFrame) return;
    this.lastFrame = frame;
    if (step.screenshot && !blank) {
      this.screenshot = step.screenshot;
      this.page = pageLine(step);
    }
    if (this.screenshot)
      this.pending = {
        url: this.screenshot,
        caption: step.goal,
        page: this.page,
      };
  }

  /**
   * Put the newest step on the platform. A refused one is never sent as a new message:
   * a transient refusal is tried again on the next render, any other by the next step.
   */
  private async showPending(): Promise<void> {
    this.stop();
    const { pending } = this;
    const post = this.requester.postLivePhoto;
    if (!pending || !post) return;
    if (Date.now() < this.refusedUntil) {
      this.scheduleEdit();
      return;
    }
    this.pending = null;
    let wait = this.options.editIntervalMs;
    try {
      if (this.photo)
        await this.photo.replace(pending.url, pending.caption, pending.page);
      else this.photo = await post(pending.url, pending.caption, pending.page);
    } catch (error) {
      if (isChatGone(error)) throw error;
      logger.warn("browser_step_photo_failed", sanitizeErrorForLog(error));
      const refused = retryAfterMs(error) ?? 0;
      wait = Math.max(wait, refused);
      this.refusedUntil = Date.now() + refused;
      if (isTransientBotFailure(classifyBotFailure(error)))
        this.pending = pending;
      else this.lastFrame = null;
    }
    this.nextEditAt = Date.now() + wait;
  }

  private scheduleEdit(): void {
    if (!this.pending || this.editTimer) return;
    this.editTimer = setTimeout(() => {
      void this.options.enqueue(() => this.showPending());
    }, this.nextEditAt - Date.now());
  }

  private async handoff(handoff: BrowserHandoffSnapshot): Promise<void> {
    // GAIA writes the ask to the user's chat app itself (browser/handoff_notify.py).
    if (handoff.status !== "pending") return;
    await this.showPending();
    // The ask lands below the photo, and the user may change the page: the next step is a new photo.
    this.photo = null;
    this.pending = null;
    this.screenshot = null;
    this.lastFrame = null;
  }
}

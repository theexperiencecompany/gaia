/**
 * A browser run on a chat platform, rendered from its work item's cards: each new
 * step as a photo under the caption the API wrote for it, a pending hand-off as one
 * message (with its take-over link when the user acts on the page), a note shown on
 * the session card, and the recap link once the run ends.
 *
 * Shown in the requester's own chat, even for a run asked for in a group: the link
 * drives their browser and a step photo can show a signed-in page. The step is
 * answered in the chat that asked, so a group's prompt says to reply there.
 */

import type { ToolTimeline } from "../../api/generated";
import type {
  BrowserHandoffSnapshot,
  BrowserStepSnapshot,
  BrowserTaskSnapshot,
} from "../../conversation/browser-cards.types";
import { cardData } from "../../conversation/selectors";
import { isChatGone } from "../utils/failure-reasons";
import { createBotLogger, sanitizeErrorForLog } from "../utils/logger";
import type { PrivateSurface } from "./follower.types";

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

const BROWSER_CREDENTIALS_SAVED_NOTE =
  "Once you're signed in, I'll save this site's session, encrypted, so I can skip the login next time. You can remove saved sites anytime in your Browser settings.";
const BROWSER_HANDOFF_DONE_PROMPT =
  "Reply here when you're done, or tell me to stop.";
const BROWSER_HANDOFF_ANSWER_PROMPT = "Reply here, or tell me to stop.";
// A run asked for in a group is answered in that group: a reply in this DM would not reach it.
const BROWSER_HANDOFF_DONE_IN_GROUP_PROMPT =
  "Press Done on the live page when you're done, or reply in the group that asked.";
const BROWSER_HANDOFF_ANSWER_IN_GROUP_PROMPT =
  "Reply in the group that asked, or tell me to stop there.";

const isSnapshot = (data: unknown): data is BrowserTaskSnapshot =>
  typeof data === "object" &&
  data !== null &&
  "kind" in data &&
  typeof data.kind === "string" &&
  CARD_KINDS.has(data.kind);

/** The browser cards in a work item's timeline, in the order the run emitted them. */
export function browserCards(timeline: ToolTimeline): BrowserTaskSnapshot[] {
  return cardData(timeline, BROWSER_CARD_TOOL).filter(isSnapshot);
}

/** Whether a run's browser is still open: it showed cards and none of them is its result yet. */
export const browserStillOpen = (
  cards: readonly BrowserTaskSnapshot[],
): boolean => cards.length > 0 && cards.every((card) => card.kind !== "result");

const isBlankTab = (url: string | null | undefined): boolean =>
  !url || url.startsWith(BLANK_TAB_PREFIX) || url === NEW_TAB_URL;

/** One run's progress on the platform: what it already showed, so a card arrives once. */
export class BrowserProgress {
  /** How many of the run's cards were rendered or were history when the follow opened. */
  private seen = 0;
  /** The page and frame of the last step shown; the same again shows nothing. */
  private lastFrame: string | null = null;

  constructor(
    private readonly requester: PrivateSurface,
    /** Sends lines to the requester the way the follower sends a notice: rendered for the platform. */
    private readonly notify: (bubbles: string[]) => Promise<void>,
  ) {}

  /** Take the run's first count cards as already delivered. */
  skip(count: number): void {
    this.seen = count;
  }

  /** Render the cards past the ones already shown. */
  async render(cards: readonly BrowserTaskSnapshot[]): Promise<void> {
    const fresh = cards.slice(this.seen);
    this.seen = cards.length;
    for (const card of fresh) await this.renderCard(card);
  }

  private async renderCard(card: BrowserTaskSnapshot): Promise<void> {
    switch (card.kind) {
      case "session":
        if (card.detail) await this.notify([card.detail]);
        return;
      case "step":
        await this.step(card);
        return;
      case "handoff":
        await this.handoff(card);
        return;
      case "result":
        if (card.replay_url)
          await this.notify([
            `📽 Here's a recap of the run: ${card.replay_url}`,
          ]);
        return;
      default: {
        const unhandled: never = card;
        return unhandled;
      }
    }
  }

  private async step(step: BrowserStepSnapshot): Promise<void> {
    // The pre-navigation blank tab has no photo worth sending, but its goal still says where the run is headed.
    if (isBlankTab(step.url)) {
      if (step.goal) await this.notify([step.goal]);
      return;
    }
    const frame = step.frame_digest ? `${step.url} ${step.frame_digest}` : null;
    if (frame !== null && frame === this.lastFrame) return;
    this.lastFrame = frame;
    if (step.screenshot) await this.photo(step.screenshot, step.goal);
    else if (step.goal) await this.notify([step.goal]);
  }

  /** A photo the platform would not take goes as its caption and link; only a gone chat stops the run. */
  private async photo(url: string, caption: string): Promise<void> {
    try {
      await this.requester.sendPhoto(url, caption);
    } catch (error) {
      if (isChatGone(error)) throw error;
      logger.warn("browser_step_photo_failed", sanitizeErrorForLog(error));
      await this.notify([`${caption}\n${url}`]);
    }
  }

  private async handoff(handoff: BrowserHandoffSnapshot): Promise<void> {
    // Only the ask needs a message: its resolution is acknowledged in the chat itself.
    if (handoff.status !== "pending") return;
    // The user may change the page in the live view: the next step is shown whatever it looks like.
    this.lastFrame = null;
    const ask = handoff.saves_login
      ? `${handoff.reason}\n${BROWSER_CREDENTIALS_SAVED_NOTE}`
      : handoff.reason;
    const link = handoff.live_view_url
      ? `Open the live browser: ${handoff.live_view_url}\n`
      : "";
    const takesOver = handoff.mode === "take_over";
    const prompt = this.requester.inTheChat
      ? takesOver
        ? BROWSER_HANDOFF_DONE_PROMPT
        : BROWSER_HANDOFF_ANSWER_PROMPT
      : takesOver
        ? BROWSER_HANDOFF_DONE_IN_GROUP_PROMPT
        : BROWSER_HANDOFF_ANSWER_IN_GROUP_PROMPT;
    await this.notify([`${ask}\n\n${link}${prompt}`]);
  }
}

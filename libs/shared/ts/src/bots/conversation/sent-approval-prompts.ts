/**
 * The approval prompts a follow sent, each edited to how its approvals ended once
 * all of them closed: decided here or on the web, expired, or withdrawn by the agent.
 * Where an edit cannot replace the prompt it arrives as a new message, so there only
 * an approval nobody answered is told.
 */

import { SCREEN_ITEM_KIND } from "../../conversation/entries";
import type { ScreenItem } from "../../conversation/types";
import type { PlatformName } from "../types";
import { PLATFORM_MARKDOWN } from "../utils/formatters";
import {
  type ApprovalRequestedEntry,
  type ClosedStatus,
  formatClosedPrompt,
} from "./approval-prompt";
import { EDITS_IN_PLACE } from "./delivery-options";
import type { SentBubble } from "./follower.types";

/** Endings the user did not choose, told even where the edit is a new message. */
const UNANSWERED: ReadonlySet<ClosedStatus> = new Set(["expired", "withdrawn"]);

interface SentPrompt {
  message: SentBubble;
  open: readonly ApprovalRequestedEntry[];
  fresh: readonly ApprovalRequestedEntry[];
}

export class SentApprovalPrompts {
  private prompts: SentPrompt[] = [];

  constructor(private readonly platform: PlatformName) {}

  /** A prompt formatApprovalPrompt(open, fresh) rendered, posted as message. */
  sent(
    message: SentBubble,
    open: readonly ApprovalRequestedEntry[],
    fresh: readonly ApprovalRequestedEntry[],
  ): void {
    this.prompts.push({ message, open, fresh });
  }

  /** Edit each prompt whose approvals the screen shows all closed, once. */
  async closeSettled(items: readonly ScreenItem[]): Promise<void> {
    const works = items.flatMap((item) =>
      item.kind === SCREEN_ITEM_KIND.WORK ? [item] : [],
    );
    const waiting = new Set(
      works.flatMap((work) => work.asking.map((ask) => ask.approval_id)),
    );
    const statuses = new Map(
      works.flatMap((work) =>
        work.approvals.map(({ data }) => [data.approval_id, data.status]),
      ),
    );
    const statusOf = ({
      approval_id,
    }: ApprovalRequestedEntry): ClosedStatus => {
      const status = statuses.get(approval_id);
      if (status === undefined || status === "waiting")
        throw new Error(`approval ${approval_id} left asking with no ending`);
      return status;
    };
    const isSettled = ({ fresh }: SentPrompt): boolean =>
      fresh.every(({ approval_id }) => !waiting.has(approval_id));
    const settled = this.prompts.filter(isSettled);
    this.prompts = this.prompts.filter((prompt) => !isSettled(prompt));
    for (const { message, open, fresh } of settled) {
      const told =
        EDITS_IN_PLACE[this.platform] ||
        fresh.some((approval) => UNANSWERED.has(statusOf(approval)));
      if (!told) continue;
      // react-doctor-disable-next-line async-await-in-loop -- prompts are edited in the order they were sent
      await message.edit(
        PLATFORM_MARKDOWN[this.platform](
          formatClosedPrompt(open, fresh, statusOf),
        ),
      );
    }
  }
}

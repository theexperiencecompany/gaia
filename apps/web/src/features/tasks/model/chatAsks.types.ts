import type { AskStep } from "@shared/api/generated";
import type { ScreenItem } from "@shared/conversation";

import type { AskingTask } from "@/features/tasks/model/askModel.types";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** One kind of thing a chat's screen holds. */
export type ChatItem<Kind extends ScreenItem["kind"]> = Extract<
  ScreenItem,
  { kind: Kind }
>;

/** One thing GAIA asked in a task's chat, as the chat shows it. */
export interface ChatAsk {
  /** The task while it still waits for you; unset once that is over. */
  open?: AskingTask;
  /** What GAIA wrote in the chat with it, as markdown. */
  told?: string;
  /** What you answered of it so far; once it is over, all that is left of it. */
  steps: AskStep[];
  /** GAIA's message holds the thing itself, so only the ways to answer stand under it. */
  isUnderMessage?: boolean;
}

export interface ChatAsks {
  /** By the message each stands in for. */
  byRow: ReadonlyMap<string, ChatAsk>;
  /** The rows that only say again what a card says. */
  hidden: ReadonlySet<string>;
  /** One that no message in the chat asked. */
  last?: ChatAsk;
  /** The row the chat ends on, when it is an open card and nothing else. */
  endsOn?: string;
}

/** What you just answered, for as long as only this browser knows it. */
export interface GivenAnswer {
  askId: string;
  asked: string;
  step: AskStep & { at: string };
}

/** All that is known of a task's chat. */
export interface ChatNow {
  items: readonly ScreenItem[];
  task?: Task;
  /** When that was read (epoch ms). */
  readAt: number;
  given?: GivenAnswer;
  /** GAIA is doing something in this chat. */
  isWorking: boolean;
}

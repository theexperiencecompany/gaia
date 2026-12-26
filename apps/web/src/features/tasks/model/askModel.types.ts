import type { AskFact, AskGroup } from "@shared/api/generated";

import type { Task } from "@/features/tasks/model/taskModel.types";

/** A task with something on it that waits for you. */
export type AskingTask = Task & { ask: NonNullable<Task["ask"]> };

/** Short answers GAIA wrote from what it already knew, read and sent together. */
export interface QuickReplies {
  /** Stands where a task's id does, in the address too. */
  id: "quick-replies";
  replies: AskingTask[];
}

/** One line under Needs you: one ask, or the short replies together. */
export type AskItem = AskingTask | QuickReplies;

/** What an ask says, in the order it is read. */
export interface AskWords {
  about: string;
  /** Unset when what it is about already says it. */
  happened?: string;
  question: string;
}

/** One group of Needs you, and its lines. */
export interface AskGroupView {
  key: AskGroup;
  title: string;
  items: AskItem[];
}

/** Has GAIA change a text the way you say, for who gets it; returns it changed. */
export type Rewrite = (
  now: string,
  change: string,
  to?: string,
) => Promise<string>;

export interface DueWords {
  text: string;
  /** Today or late. */
  isPressing: boolean;
}

export interface TextPart {
  text: string;
  /** Where these words were read; unset for the rest of the sentence. */
  fact?: AskFact;
}

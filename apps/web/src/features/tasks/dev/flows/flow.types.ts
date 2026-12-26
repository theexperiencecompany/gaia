import type { TaskResponse, TaskRunResponse } from "@shared/api/generated";

import type { KeptEdits } from "@/features/tasks/stores/askEditsStore";

/** What forces one of our screens into a state it only reaches while it is used. */
export interface Forced {
  /** What the user did to it before answering. */
  edits?: Partial<KeptEdits>;
  /** What they just answered, still held. */
  undo?: string;
  /** What GAIA did for the task before. */
  runs?: TaskRunResponse[];
  /** What the files on it look like, by their id: the board asks no server. */
  pictures?: Readonly<Record<string, string[]>>;
  /** What is in them, for those that are read whole. */
  whole?: Readonly<Record<string, string>>;
}

/** Something the user sees: one of our own screens fed with a task, or a text in a chat app. */
export type Shown =
  | ({ on: "phone" | "page" | "row"; task: TaskResponse } & Forced)
  | { on: "message"; text: string; buttons?: string[] };

/** One thing the user does with what they see, and the moment it leads to; without one, that ends it. */
export interface Step {
  does: string;
  to?: string;
}

/** One moment of a day. What GAIA must do here is the truth its tests are written from. */
export interface Moment {
  id: string;
  at: string;
  /** What happened, before GAIA does anything. */
  happens: string;
  must: string;
  never?: string;
  /** Unset when GAIA rightly says nothing. */
  shows?: Shown;
  next?: Step[];
}

export interface Day {
  id: string;
  person: string;
  /** Who they are, in one line. */
  who: string;
  /** What is connected, and what they told GAIA before this day. */
  setUp: string[];
  moments: Moment[];
}

export type Verdict = "good" | "weak" | "missing";

/** In which round I would fix it. */
export type Round = "first" | "next" | "later";

/** One kind of ask in one state: what it looks like today, and what is wrong with that. */
export interface StateCell {
  kind: string;
  state: string;
  verdict: Verdict;
  /** What the user runs into; unset when it is good. */
  problem?: string;
  /** What I would do about it. */
  fix?: string;
  round?: Round;
  shows?: Shown;
}

import type { TaskResponse } from "@shared/api/generated";

/** Something the user sees: one of our own screens fed with a task, or a text in a chat app. */
export type Shown =
  | { on: "phone" | "page" | "row"; task: TaskResponse }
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

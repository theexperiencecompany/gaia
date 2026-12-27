import type { TaskFailure } from "@shared/api/generated";
import { format, parseISO } from "date-fns";

import { atMoment, CLOCK, onDay } from "@/features/tasks/model/momentWords";
import type { Task, TaskRun } from "@/features/tasks/model/taskModel.types";

/** "Didn't work today": the chip on a failed task's page. */
export const failedDay = ({ at }: TaskFailure) =>
  `Didn't work ${onDay(parseISO(at))}`;

/** When it broke off and why, as the one line under its name in the list. */
export function failedLine({ at, why }: TaskFailure): string {
  const broke = parseISO(at);
  const day = onDay(broke);
  const when = day === "today" ? `at ${format(broke, CLOCK)}` : day;
  return [`Didn't work ${when}.`, why].filter(Boolean).join(" ");
}

/**
 * Whether the list points at a failed task: until its page was opened, and for as long as GAIA
 * stopped, since then only you can set it going again.
 */
export const standsOut = ({ failure }: Pick<Task, "failure">) =>
  failure !== undefined && (failure.is_unseen || failure.after === "stopped");

/** What GAIA does next by itself, as the engine has planned it. */
function nextOf({ after, after_at }: TaskFailure): string | undefined {
  if (after === "tries_again" && after_at)
    return `I try again by myself ${atMoment(parseISO(after_at))}.`;
  if (after === "comes_round" && after_at)
    return `I do this again ${atMoment(parseISO(after_at))}.`;
  if (after === "when_it_happens")
    return "I start again the next time it happens.";
  return undefined;
}

/** What comes of a failed task, in a sentence or two of GAIA's. */
export function whatIsNext(failure: TaskFailure): string {
  const next = nextOf(failure);
  if (!failure.may_be_half_done)
    return (
      next ??
      "I stopped here. Try again, or tell me in the chat what to change."
    );
  const why = "Part of it may already be done, so I didn't start over.";
  return `${why} ${next ?? "Look in the chat before you try again."}`;
}

/** The failed run as its page tells it before the runs themselves have loaded. */
export const runOf = ({ run_id, at, why }: TaskFailure): TaskRun => ({
  id: run_id,
  startedAt: at,
  outcome: "failed",
  summary: why ?? FAILED_WITH_NO_WORD,
  trace: [],
});

/** Read after GAIA's name, for a run nobody knows more about. */
export const FAILED_WITH_NO_WORD = "couldn't get this done";

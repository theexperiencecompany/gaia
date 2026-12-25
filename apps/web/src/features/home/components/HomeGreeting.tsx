"use client";

import { getSimpleTimeGreeting } from "@shared/utils";

import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { AppMark } from "@/features/tasks/components/asks/AppMark";
import { dueWords, isQuickReplies } from "@/features/tasks/model/askModel";
import type { AskItem } from "@/features/tasks/model/askModel.types";

const plural = (count: number, one: string) =>
  `${count} ${one}${count === 1 ? "" : "s"}`;

/** When the soonest of them is due today, in the middle of a sentence: "today by 12 PM". */
const firstDue = (asks: AskItem[]) =>
  asks
    .flatMap((item) => (isQuickReplies(item) ? [] : (dueWords(item) ?? [])))
    .find((due) => due.isPressing)
    ?.text.replace(/^./, (first) => first.toLowerCase());

/** Good morning, what waits for you, and what is left of the day. */
export function HomeGreeting({
  asks,
  meetingsLeft,
  isReady,
}: {
  asks: AskItem[];
  /** Unset while there is no calendar to read. */
  meetingsLeft?: number;
  /** What waits is known, so nothing is said that a second later is not so. */
  isReady: boolean;
}) {
  const name = useCurrentUser()?.name?.split(" ")[0];
  const due = firstDue(asks);
  return (
    <header>
      <h1 className="text-3xl leading-9 font-medium tracking-tight text-ink-strong">
        {[getSimpleTimeGreeting(), name].filter(Boolean).join(", ")}
      </h1>
      <p className="mt-3 min-h-18 text-xl leading-9 text-pretty text-ink-muted">
        {isReady && asks.length === 0 && "Nothing needs you right now. "}
        {isReady && asks.length > 0 && (
          <>
            <b className="font-medium text-ink">
              {plural(asks.length, "thing")}
            </b>{" "}
            {asks.length === 1 ? "needs" : "need"} you
            {due && (
              <>
                , the first <b className="font-medium text-ink">{due}</b>
              </>
            )}
            .{" "}
          </>
        )}
        {meetingsLeft === 0 && "No more meetings today."}
        {meetingsLeft !== undefined && meetingsLeft > 0 && (
          <>
            You have{" "}
            <span className="mr-1.5 inline-flex align-middle">
              <AppMark id="googlecalendar" size={24} />
            </span>
            <b className="font-medium text-ink">
              {plural(meetingsLeft, "meeting")}
            </b>{" "}
            left today.
          </>
        )}
      </p>
    </header>
  );
}

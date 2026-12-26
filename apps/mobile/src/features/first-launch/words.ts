import type { MascotActivity } from "@gaia/shared/mascot/state";

export type Lines = readonly [first: string, second: string];

/** One title, what GAIA does while it says it, and when, in seconds after the words come. */
export interface Title {
  at: number;
  lines: Lines;
  activity?: MascotActivity;
  /** Whether each line takes its time coming into focus. */
  isSlow: readonly [boolean, boolean];
}

export const HELLO: Lines = ["Hi,", "I’m GAIA"];
const ASK = "Hand me";
export const LAST: Lines = [ASK, "anything"];
export const UNDER_TITLE = "Work, life, all of it. I’ll get it done.";

const HELLO_S = 2.3;
const EACH_S = 1.75;
const QUICKER_S = 0.06;

const day = (now: Date): MascotActivity["date"] => ({
  day: now.getDate(),
  month: now.toLocaleString("en-US", { month: "short" }).toUpperCase(),
});

/** What GAIA says when it has landed. Each thing is one it can really do, and it holds it while it says so. */
export function introduction(now: Date): readonly Title[] {
  const things: readonly [string, MascotActivity][] = [
    ["your email", { state: "email" }],
    ["your calendar", { state: "scheduling", date: day(now) }],
    ["your to-dos", { state: "checklist" }],
    ["the Q3 deck", { state: "creating" }],
    ["dinner on Friday", { state: "places" }],
  ];
  let at = HELLO_S;
  const asked = things.map(([thing, activity], i): Title => {
    const title: Title = {
      at,
      lines: [ASK, thing],
      activity,
      isSlow: [true, i === 0],
    };
    at += EACH_S - i * QUICKER_S;
    return title;
  });
  return [
    { at: 0, lines: HELLO, isSlow: [true, true] },
    ...asked,
    { at, lines: LAST, isSlow: [true, true] },
  ];
}

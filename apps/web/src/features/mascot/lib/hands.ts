import type {
  HandsFullActivity,
  MascotHandle,
} from "@shared/sign-in/mascot.types";
import { appLogo, calendarPage, paperPicture } from "./handPictures";

/** A page of a calendar in its hands, on a ball of 400. */
const CALENDAR_SIZE = 190;
const EMPTY = { size: 0, turns: 0, mood: "" };

/** What an act has in its hands, how it holds that, and what to call it. */
function handful({ app, paper, date }: HandsFullActivity) {
  if (app) return { key: app, grip: EMPTY, draw: () => appLogo(app) };
  if (paper)
    return {
      key: paper.src,
      grip: { size: paper.size, turns: paper.turns ?? 0, mood: paper.mood },
      draw: () => paperPicture(paper.src),
    };
  if (date)
    return {
      key: `${date.day} ${date.month}`,
      grip: { ...EMPTY, size: CALENDAR_SIZE },
      draw: () => calendarPage(date),
    };
  return null;
}

/** An act as this player can show it: the calendar of the animated file has its date left blank, so GAIA holds one of its own. */
export const showable = (activity: HandsFullActivity): HandsFullActivity =>
  activity.state === "scheduling" && activity.date
    ? { ...activity, state: "idle" }
    : activity;

/** Fills one GAIA's hands with what it works with. What is given while another picture loads is the one it holds. */
export function createHands(mascot: Pick<MascotHandle, "grip" | "give">) {
  let given = "";
  return async (activity: HandsFullActivity): Promise<void> => {
    const holds = handful(activity);
    mascot.grip(holds?.grip ?? EMPTY);
    const giving = holds?.key ?? "";
    if (giving === given) return;
    given = giving;
    // One paper is flipped straight to the next, never put away between them.
    if (!activity.paper) mascot.give(null);
    if (!holds) return;
    const picture = await holds.draw();
    if (giving === given) mascot.give(picture);
  };
}

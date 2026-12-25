/** What GAIA says in the window's title, one line melting into the next. */

import type { Gaia } from "./gaia";
import type { Activity } from "./mascot";
import { EASE } from "./stage";

const ASK = "Hand me";
const LAST = "anything";
const HELLO_MS = 2300;
const THING_MS = 1650;

/** Each is something GAIA can do, and it holds it while it says so. */
function thingsToHand(): { say: string; activity: Activity }[] {
  const today = new Date();
  const month = today.toLocaleString("en-US", { month: "short" });
  const date = { day: today.getDate(), month: month.toUpperCase() };
  return [
    { say: "your email", activity: { state: "email" } },
    { say: "your calendar", activity: { state: "scheduling", date } },
    { say: "your to-dos", activity: { state: "checklist" } },
    { say: "the Q3 deck", activity: { state: "creating" } },
    { say: "dinner on Friday", activity: { state: "places" } },
  ];
}

/** Our display face has no apostrophe, so its comma is lifted into the place of one. */
function letters(text: string): (string | HTMLElement)[] {
  return text.split("’").flatMap((part, i) => {
    if (i === 0) return [part];
    const mark = document.createElement("i");
    mark.className = "mark";
    mark.textContent = ",";
    return [mark, part];
  });
}

function slot(): HTMLSpanElement {
  const span = document.createElement("span");
  span.className = "slot";
  span.setAttribute("aria-hidden", "true");
  return span;
}

/** One line melts out of focus as the next comes into it, in the same place. */
function melt(place: HTMLElement, text: string, delay = 0): void {
  const old = [...place.children];
  if (place.dataset["text"] === text) return;
  place.dataset["text"] = text;
  const next = document.createElement("span");
  next.append(...letters(text));
  place.append(next);
  for (const line of old)
    line
      .animate(
        [
          { opacity: 1, filter: "blur(0)", transform: "none" },
          { opacity: 0, filter: "blur(16px)", transform: "scale(.95)" },
        ],
        { duration: 450, easing: "cubic-bezier(.4,0,.6,1)", fill: "forwards" },
      )
      .finished.then(() => line.remove(), console.error);
  next.animate(
    [
      { opacity: 0, filter: "blur(18px)", transform: "scale(1.06)" },
      { opacity: 1, filter: "blur(0)", transform: "none" },
    ],
    {
      duration: 850,
      delay: old.length > 0 ? 160 : delay,
      easing: EASE,
      fill: "backwards",
    },
  );
}

interface Introduction {
  /** Go straight to the last line. */
  settle: () => void;
  /** Say nothing more: something else is in the window now. */
  stop: () => void;
}

/** GAIA says who it is, then what they can hand it. */
export function introduce(title: HTMLElement, gaia: Gaia): Introduction {
  const [first, second] = [slot(), slot()];
  title.setAttribute("aria-label", `Hi, I’m GAIA. ${ASK} ${LAST}.`);
  title.replaceChildren(first, second);
  melt(first, "Hi,");
  melt(second, "I’m GAIA", 160);

  const timers: number[] = [];
  const stop = () => {
    for (const timer of timers.splice(0)) clearTimeout(timer);
  };
  const settle = () => {
    stop();
    if (second.dataset["text"] === LAST) return;
    melt(first, ASK);
    melt(second, LAST);
    gaia.rest({ mood: "neutral" });
    gaia.act({ mood: "beam" }, 1300);
  };
  const things = thingsToHand();
  things.forEach(({ say, activity }, i) => {
    timers.push(
      window.setTimeout(
        () => {
          melt(first, ASK);
          melt(second, say);
          gaia.rest(activity);
        },
        HELLO_MS + i * THING_MS,
      ),
    );
  });
  timers.push(window.setTimeout(settle, HELLO_MS + things.length * THING_MS));
  return { settle, stop };
}

/** The finished title, for somebody who has already heard the rest. */
export function sayAnything(title: HTMLElement): void {
  title.textContent = `${ASK} ${LAST}`;
}

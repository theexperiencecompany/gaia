import type { MomentResponse } from "../api/generated";
import type { StarterPrompt } from "../chat";
import type { MascotActivity } from "./activity";

export type Suggestion = Pick<StarterPrompt, "prompt" | "icon">;

/** What is going on, from the server; null when it knows of nothing. */
export type Moment = MomentResponse["moment"];

/** How a new chat opens: what GAIA says, does and offers first. */
export interface Opening {
  greeting: string;
  line: string | null;
  activity: MascotActivity;
  /** The server knew of nothing, so it went by the clock. */
  isByClock?: boolean;
  /** About the moment itself, before the usual suggestions. */
  suggestions: readonly Suggestion[];
}

const MINUTE_MS = 60_000;
const FRIDAY = 5;

const clockTime = (at: Date) =>
  at.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });

const today = (now: Date) => ({
  day: now.getDate(),
  month: now
    .toLocaleString("en-US", { month: "short" })
    .toUpperCase()
    .slice(0, 3),
});

/** What the clock alone says. */
function openingByClock(now: Date, name: string | undefined): Opening {
  const hour = now.getHours();
  const to = name ? `, ${name}` : "";
  const says = (
    greeting: string,
    activity: MascotActivity,
    line: string | null = null,
  ): Opening => ({
    greeting,
    line,
    activity,
    isByClock: true,
    suggestions: [],
  });

  if (hour < 5 || hour >= 22)
    return says(
      `Still up${to}?`,
      { state: "asleep" },
      "I can take it from here.",
    );
  if (hour < 12) return says(`Good morning${to}`, { state: "morningBrief" });
  if (hour < 17) return says(`Good afternoon${to}`, { state: "idle" });
  if (now.getDay() === FRIDAY)
    return says(`That's the week${to}`, { state: "idle", mood: "wink" });
  return says(`Good evening${to}`, { state: "reading" });
}

/** Words for the moment the server found, or what the clock says when it found none. */
export function openingFor(
  moment: Moment | undefined,
  now: Date,
  name: string | undefined,
): Opening {
  switch (moment?.kind) {
    case "event": {
      const { title } = moment;
      const starts = new Date(moment.starts_at);
      const minutes = Math.ceil((starts.getTime() - now.getTime()) / MINUTE_MS);
      if (now >= new Date(moment.ends_at)) break;
      if (minutes <= 0)
        return {
          greeting: `Busy until ${clockTime(new Date(moment.ends_at))}`,
          line: `${title} is on now.`,
          activity: { state: "idle", mood: "focused" },
          suggestions: [
            { prompt: "Turn my meeting notes into action items", icon: "task" },
          ],
        };
      return {
        greeting: `${title} at ${clockTime(starts)}`,
        line: minutes === 1 ? "In a minute." : `In ${minutes} minutes.`,
        activity: { state: "scheduling", date: today(now) },
        suggestions: [{ prompt: `Prep me for ${title}`, icon: "calendar" }],
      };
    }
    case "reminder":
      return {
        greeting: moment.title,
        line: `I'll remind you at ${clockTime(new Date(moment.due_at))}.`,
        activity: { state: "reminding" },
        suggestions: [],
      };
    case "mail": {
      const { count, sender } = moment;
      const others = count - 1;
      if (!sender)
        return {
          greeting:
            count === 1
              ? "One email needs a reply"
              : `${count} emails need a reply`,
          line: count === 1 ? "I can draft it." : "I can draft them.",
          activity: { state: "email" },
          suggestions: [
            { prompt: "Draft replies to emails waiting on me", icon: "pencil" },
          ],
        };
      return {
        greeting: `${sender} is waiting on you`,
        line:
          others > 0
            ? `${others} more ${others === 1 ? "email needs" : "emails need"} a reply.`
            : null,
        activity: { state: "email" },
        suggestions: [{ prompt: `Reply to ${sender}`, icon: "mail" }],
      };
    }
    case "all_clear":
      return {
        greeting: name ? `All clear, ${name}` : "All clear",
        line: "Nothing left for today.",
        activity: { state: "celebrating" },
        suggestions: [],
      };
  }
  return openingByClock(now, name);
}

/**
 * The new-chat greeting, copied from
 * libs/shared/ts/src/utils/greetingUtils.ts. The React page picks a random
 * template per mount; `random` is injectable so a test can pin the choice.
 */

import { fixtureHour, fixtureRandom } from "./fixture";

const morningGreetings = [
  "What's brewing today{name}?",
  "Rise and conquer{name}!",
  "Today's mission{name}?",
  "Morning{name}, champion!",
  "Let's make magic happen{name}",
  "Fresh day, fresh possibilities{name}",
  "What adventure awaits{name}?",
  "Time to shine bright{name}",
  "Ready to crush it{name}?",
  "New day, new wins{name}",
  "Morning energy activated{name}",
  "What's the game plan{name}?",
  "Sunrise = fresh start{name}",
  "Let's build something cool{name}",
];

const afternoonGreetings = [
  "Afternoon check-in{name}. What's next?",
  "Back at it{name}. Keep pushing.",
  "Midday momentum{name}, let's move.",
  "How's the grind going{name}?",
  "Push through the slump{name}.",
  "Let's close some loops{name}.",
  "Keep stacking wins{name}.",
  "Any progress updates{name}?",
  "Execution mode: ON{name}.",
  "Time to refocus{name}.",
  "Dial it back in{name}.",
  "Momentum compounds{name}.",
  "Still building strong{name}?",
  "Halfway there{name}, keep going.",
  "Let's lock in the second half{name}.",
];

const eveningGreetings = [
  "Evening grind{name}, what's left?",
  "Day's endgame{name}. One last push?",
  "Time to finish strong{name}.",
  "Evening hustle check{name}.",
  "Closing hours = clutch hours{name}.",
  "Strong finish > strong start{name}.",
  "Any loose ends to wrap{name}?",
  "End the day on your terms{name}.",
  "Final sprint of the day{name}.",
  "Keep it sharp till the end{name}.",
  "What's tonight's plan{name}?",
  "Last task before rest{name}?",
  "Push through, then recharge{name}.",
  "Evening clarity unlocked{name}.",
  "Let's seal today's wins{name}.",
];

const nightGreetings = [
  "Late hours, clear thoughts{name}.",
  "What's the midnight mission{name}?",
  "Silence fuels creativity{name}.",
  "Night grind = no distractions{name}.",
  "Moonlight mode: ON{name}.",
  "Ideas flow better after dark{name}.",
  "Still cooking something{name}?",
  "Midnight clarity unlocked{name}.",
  "Night shift in progress{name}.",
  "Who needs 9 to 5 anyway{name}?",
  "Dark hours, bright ideas{name}.",
  "World's quiet, your turn{name}.",
  "Night = deep work zone{name}.",
  "Late night energy unlocked{name}.",
  "Tomorrow prep starts now{name}.",
];

const greetingsForHour = (hour: number): readonly string[] => {
  if (hour >= 5 && hour < 12) return morningGreetings;
  if (hour >= 12 && hour < 17) return afternoonGreetings;
  if (hour >= 17 && hour < 21) return eveningGreetings;
  return nightGreetings;
};

/**
 * `getCompleteTimeBasedGreeting`: one of the day's templates with the user's
 * first name filled in. `hour` and `random` are inputs so the choice is
 * reproducible off the browser clock.
 */
export const timeBasedGreeting = (
  userName: string | undefined,
  hour: number,
  random: () => number = Math.random,
): string => {
  const greetings = greetingsForHour(hour);
  const index = Math.floor(random() * greetings.length);
  // A random() of exactly 1 would run past the end; clamp like an index read.
  const template = greetings[Math.min(index, greetings.length - 1)] ?? "";

  const trimmed = userName?.trim() ?? "";
  if (trimmed === "") return template.replace("{name}", "");

  const firstName = trimmed.split(" ")[0] ?? "";
  return template.replace("{name}", `, ${firstName}`);
};

/** The React call site: the current user's name and the browser clock. */
export const greetingNow = (userName?: string): string =>
  timeBasedGreeting(userName, fixtureHour(), fixtureRandom());

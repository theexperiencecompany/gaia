/** How long the suggestion takes to arrive after a to-do is made. */
export const OFFER_MS = 900;

/**
 * Prototype suggestions, picked by a word in the title. The API's version is one
 * small model call per new to-do, and like this one it may answer with nothing.
 */
const OFFERS: [RegExp, string][] = [
  [
    /\b(birthday|gift|present)\b/i,
    "Suggest three gifts under $50 that can arrive in time",
  ],
  [
    /\b(pay|bill|invoice|rent)\b/i,
    "Find the latest bill in your email and check the amount",
  ],
  [
    /\b(send|email|reply|write|draft)\b/i,
    "Write a first draft from your past emails for you to edit",
  ],
  [
    /\b(renew|insurance|quote|compare)\b/i,
    "Compare three options and put the prices side by side",
  ],
  [
    /\b(book|appointment|reserve)\b/i,
    "Find openings that fit your calendar this week",
  ],
  [
    /\b(buy|order|get)\b/i,
    "Compare prices and send you a link to the best one",
  ],
  [
    /\b(call|meet|pick up|collect|drop off)\b/i,
    "Find a free half hour this week and hold it on your calendar",
  ],
];

export const demoOffer = (title: string): string | undefined =>
  OFFERS.find(([words]) => words.test(title))?.[1];

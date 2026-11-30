/**
 * Dev-only determinism seam for the chat landing. The greeting template and
 * the starter-prompt shuffle are cosmetic randomness, so a visual check cannot
 * compare two renderers unless both pick the same values. `sessionStorage` is
 * the fixture because a Playwright init script can set it before any page
 * script runs, and devtools can pin it by hand.
 *
 * Shape, under `gaia.chat.fixture`: `{ "hour": 9, "random": 0.42 }`. Unset in
 * normal use, where the browser clock and `Math.random` apply.
 */

export interface ChatFixture {
  readonly hour?: number;
  readonly random?: number;
}

export const CHAT_FIXTURE_KEY = "gaia.chat.fixture";

const readFixture = (): ChatFixture | null => {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(CHAT_FIXTURE_KEY);
    return raw === null ? null : (JSON.parse(raw) as ChatFixture);
  } catch {
    return null;
  }
};

/** The fixture's hour, or the browser's. */
export const fixtureHour = (): number => {
  const hour = readFixture()?.hour;
  return typeof hour === "number" && Number.isFinite(hour)
    ? hour
    : new Date().getHours();
};

/**
 * The fixture's constant random value, or `Math.random`. A constant rather
 * than a seeded sequence so both renderers agree even if they consume the
 * values in a different order.
 */
export const fixtureRandom = (): (() => number) => {
  const value = readFixture()?.random;
  return typeof value === "number" && Number.isFinite(value)
    ? () => value
    : Math.random;
};

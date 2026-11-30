/**
 * Dev-only determinism seam for the chat landing, mirroring
 * packages/effect-ui/src/pages/chat/fixture.ts. `sessionStorage` under
 * `gaia.chat.fixture` pins the greeting hour and the cosmetic random value so
 * the React and Effect UI landings pick the same greeting and prompts for a
 * screenshot. Unset in normal use.
 *
 * It is read through functions, not at module scope, because the fixture is
 * set by a Playwright init script before the bundle evaluates and because the
 * landing recomputes these values after the user query resolves.
 */

export const CHAT_FIXTURE_KEY = "gaia.chat.fixture";

export interface ChatFixture {
  readonly hour?: number;
  readonly random?: number;
}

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
export const getChatFixtureHour = (): number => {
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
export const getChatFixtureRandom = (): (() => number) => {
  const value = readFixture()?.random;
  return typeof value === "number" && Number.isFinite(value)
    ? () => value
    : Math.random;
};

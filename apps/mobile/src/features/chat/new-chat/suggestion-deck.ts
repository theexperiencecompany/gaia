import type { StarterPrompt } from "@gaia/shared/chat";

export type Suggestion = Pick<StarterPrompt, "prompt" | "icon">;

const SHOWN = 3;

/** The suggestions on screen, and the ones that wait their turn: nothing repeats until all were seen. */
export interface Deck {
  shown: readonly Suggestion[];
  waiting: readonly Suggestion[];
}

export const dealFrom = (all: readonly Suggestion[]): Deck => ({
  shown: all.slice(0, SHOWN),
  waiting: all.slice(SHOWN),
});

/** Three others: the next ones, or going back, the ones before. */
export function turnPage({ shown, waiting }: Deck, isBack: boolean): Deck {
  if (waiting.length < SHOWN) return { shown, waiting };
  return isBack
    ? {
        shown: waiting.slice(-SHOWN),
        waiting: [...shown, ...waiting.slice(0, -SHOWN)],
      }
    : {
        shown: waiting.slice(0, SHOWN),
        waiting: [...waiting.slice(SHOWN), ...shown],
      };
}

/** One line becomes another; the rest stay where they are. */
export function changeLine({ shown, waiting }: Deck, line: number): Deck {
  const [next, ...later] = waiting;
  const leaving = shown[line];
  if (!next || !leaving) return { shown, waiting };
  return {
    shown: shown.map((one, nth) => (nth === line ? next : one)),
    waiting: [...later, leaving],
  };
}

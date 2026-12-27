import { create } from "zustand";
import { createJSONStorage, devtools, persist } from "zustand/middleware";

/** A text that could take a change you made in another. */
export interface Changeable {
  id: string;
  now: string;
  to?: string;
}

/** One change GAIA makes in several texts. */
export interface SharedChange {
  /** What you asked for. */
  said: string;
  /** Unset once it is through. */
  progress?: { done: number; of: number };
  /** The ones it did not work for, to try again. */
  missed?: Changeable[];
}

/** What you did to an ask before you answered it. */
export interface KeptEdits {
  /** The mail in your words. */
  words?: string;
  picked?: string;
  /** Each action's or reply's text in your words, by its id. */
  own: Readonly<Record<string, string>>;
  /** The ones you unticked. */
  leftOut: readonly string[];
  /** The files that stay behind when you say yes. */
  filesOut?: readonly string[];
  /** How many texts GAIA is changing right now: until it is none, a yes would send them half changed. */
  underWay: number;
  shared?: SharedChange;
  /** What you just asked about it, while GAIA looks for the answer. */
  asking?: string;
}

export const NO_EDITS: KeptEdits = { own: {}, leftOut: [], underWay: 0 };

interface AskEditsState {
  byAsk: Readonly<Record<string, KeptEdits>>;
  change: (ask: string, change: (now: KeptEdits) => Partial<KeptEdits>) => void;
}

/** What is worth keeping once the page is gone: what GAIA had under way ends with it. */
const settled = ({
  shared: _shared,
  asking: _asking,
  ...edits
}: KeptEdits): KeptEdits => ({
  ...edits,
  underWay: 0,
});

/** Your edits outlive the page they were made on: a look at the next ask, its card in the list or a reload loses none of them. */
export const useAskEditsStore = create<AskEditsState>()(
  devtools(
    persist(
      (set) => ({
        byAsk: {},
        change: (ask, change) =>
          set(
            ({ byAsk }) => {
              const now = byAsk[ask] ?? NO_EDITS;
              return { byAsk: { ...byAsk, [ask]: { ...now, ...change(now) } } };
            },
            false,
            "askEdits/change",
          ),
      }),
      {
        name: "ask-edits",
        // Of this tab alone, and gone with it: they are words to other people.
        storage: createJSONStorage(() => sessionStorage),
        partialize: ({ byAsk }) => ({
          byAsk: Object.fromEntries(
            Object.entries(byAsk).map(([ask, edits]) => [ask, settled(edits)]),
          ),
        }),
      },
    ),
    { name: "askEdits-store" },
  ),
);

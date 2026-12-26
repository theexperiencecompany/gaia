import { shuffleStarterPrompts } from "@shared/chat";
import type { Suggestion } from "@shared/mascot/moments";
import { changeLine, type Deck, dealFrom } from "@shared/mascot/suggestionDeck";
import { useReducedMotion } from "motion/react";
import { useEffect, useMemo, useState } from "react";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { useInputText } from "@/stores/composerStore";

/** One line becomes another this often, while nobody writes or reaches for one. */
const CHANGE_MS = 7000;

/** The suggestions on screen: the moment's own first, then the usual ones for what this person does. */
export function useSuggestionDeck(first: readonly Suggestion[]) {
  const profession = useCurrentUser()?.onboarding?.preferences?.profession;
  const isWriting = useInputText().length > 0;
  const isStill = useReducedMotion() ?? false;
  const [isTouched, setIsTouched] = useState(false);
  const usual = useMemo(() => shuffleStarterPrompts(profession), [profession]);
  // Compared as text: the moment is asked for again every minute.
  const own = JSON.stringify(first);
  const all = useMemo(() => {
    const ofNow = JSON.parse(own) as Suggestion[];
    const known = new Set(ofNow.map(({ prompt }) => prompt));
    return [...ofNow, ...usual.filter(({ prompt }) => !known.has(prompt))];
  }, [own, usual]);
  const [dealt, setDealt] = useState<{
    from: readonly Suggestion[];
    deck: Deck;
    changes: number;
  }>(() => ({ from: all, deck: dealFrom(all), changes: 0 }));
  if (dealt.from !== all)
    setDealt({ from: all, deck: dealFrom(all), changes: 0 });

  const changesByItself = !isWriting && !isTouched && !isStill;
  const { changes } = dealt;
  // Counted again from every change and every touch, so a line never goes just as it is reached for.
  useEffect(() => {
    if (!changesByItself) return;
    const timer = setTimeout(
      () =>
        setDealt((now) => ({
          ...now,
          deck: changeLine(now.deck, now.changes % now.deck.shown.length),
          changes: now.changes + 1,
        })),
      CHANGE_MS,
    );
    return () => clearTimeout(timer);
  }, [changesByItself, changes]);

  return {
    shown: dealt.deck.shown,
    touching: {
      onPointerEnter: () => setIsTouched(true),
      onPointerLeave: () => setIsTouched(false),
      onFocus: () => setIsTouched(true),
      onBlur: () => setIsTouched(false),
    },
  };
}

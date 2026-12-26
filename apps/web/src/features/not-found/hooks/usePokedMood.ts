import { useCallback, useEffect, useState } from "react";

/** What each click brings out, in turn: it is glad, then has enough, then makes up. */
const MOODS = [
  "surprised",
  "beam",
  "wink",
  "hearts",
  "cheeky",
  "stars",
  "squeezed",
  "annoyed",
  "adoring",
];
const MOOD_MS = 2200;

/** A new mood on every click, gone a moment after the last one. */
export function usePokedMood(): {
  mood: string | null;
  poke: () => void;
} {
  const [pokes, setPokes] = useState(0);
  const [isFelt, setIsFelt] = useState(false);

  useEffect(() => {
    if (pokes === 0) return;
    setIsFelt(true);
    const over = setTimeout(() => setIsFelt(false), MOOD_MS);
    return () => clearTimeout(over);
  }, [pokes]);

  return {
    mood: isFelt ? MOODS[(pokes - 1) % MOODS.length] : null,
    poke: useCallback(() => setPokes((n) => n + 1), []),
  };
}

import { useEffect, useState } from "react";
import { CHAT_STATES, type ChatMoment, type ChatState } from "./states";

/** How long a state that stays is shown when all of them are played. */
const EACH_MS = 3200;

const stateFromUrl = (): ChatState =>
  CHAT_STATES.find(
    ({ id }) => id === new URLSearchParams(location.search).get("state"),
  ) ?? CHAT_STATES[0];

interface Play {
  state: ChatState;
  moments: readonly ChatMoment[];
  nth: number;
  /** Counts the plays, so one played again starts anew. */
  run: number;
}

/** Plays the states: one by itself, or each after the other. */
export function usePlay() {
  const [play, setPlay] = useState<Play>(() => {
    const state = stateFromUrl();
    return { state, moments: state.moments(), nth: 0, run: 0 };
  });
  const [playsAll, setPlaysAll] = useState(false);
  const { state, moments, nth } = play;
  const moment = moments[nth];

  const open = (next: ChatState) => {
    const url = new URL(location.href);
    url.searchParams.set("state", next.id);
    history.replaceState(null, "", url);
    setPlay(({ run }) => ({
      state: next,
      moments: next.moments(),
      nth: 0,
      run: run + 1,
    }));
  };
  const step = (by: number) => {
    const from = CHAT_STATES.indexOf(state);
    open(CHAT_STATES[(from + by + CHAT_STATES.length) % CHAT_STATES.length]);
  };

  useEffect(() => {
    const isLast = nth === moments.length - 1;
    if (isLast && !playsAll) return;
    const timer = setTimeout(
      () => {
        if (isLast) step(1);
        else setPlay((now) => ({ ...now, nth: now.nth + 1 }));
      },
      isLast ? EACH_MS : moment.ms,
    );
    return () => clearTimeout(timer);
  }, [play, playsAll]);

  return {
    ...play,
    moment,
    playsAll,
    setPlaysAll,
    open,
    step,
    replay: () => open(state),
  };
}

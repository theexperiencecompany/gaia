import { useEffect, useEffectEvent, useState } from "react";
import { CHAT_STATES, type ChatMoment, type ChatState } from "./states";

/** How long a state that stays is shown when all of them are played. */
const EACH_MS = 3200;
/** Long enough to see a suggestion change. */
const NEW_CHAT_MS = 5000;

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

/** Plays the states: one by itself, over and over if it `loops`, or each after the other; a `group` is played through and through. */
export function usePlay({
  loops = false,
  group,
}: {
  loops?: boolean;
  group?: ChatState["group"];
} = {}) {
  const [play, setPlay] = useState<Play>(() => {
    const state = group
      ? (CHAT_STATES.find((one) => one.group === group) ?? CHAT_STATES[0])
      : stateFromUrl();
    return { state, moments: state.moments(), nth: 0, run: 0 };
  });
  const [playsAll, setPlaysAll] = useState(false);
  const { state, moments, nth } = play;
  const moment = moments[nth];

  const open = (next: ChatState) => {
    if (!loops) {
      const url = new URL(location.href);
      url.searchParams.set("state", next.id);
      history.replaceState(null, "", url);
    }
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

  const nextInGroup = () => {
    const own = CHAT_STATES.filter((one) => one.group === group);
    open(own[(own.indexOf(state) + 1) % own.length]);
  };

  const isLast = nth === moments.length - 1;
  const goOn = useEffectEvent(() => {
    if (isLast && group) nextInGroup();
    else if (isLast && loops) open(state);
    else if (isLast) step(1);
    else setPlay((now) => ({ ...now, nth: now.nth + 1 }));
  });
  const stays = group ? NEW_CHAT_MS : EACH_MS;
  const isOver = isLast && !playsAll && !loops;
  // A moment is a new object each time it is played, so the same one again waits anew.
  useEffect(() => {
    if (isOver) return;
    const timer = setTimeout(goOn, isLast ? stays : moment.ms);
    return () => clearTimeout(timer);
  }, [isOver, isLast, stays, moment]);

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

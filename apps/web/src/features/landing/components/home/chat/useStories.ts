import { type RefObject, useEffect, useReducer, useState } from "react";
import {
  STORIES,
  type Story,
} from "@/features/landing/components/home/chat/stories";
import type { MascotActivity } from "@/features/mascot/utils/mascotState";

const PHASES = [
  "asked",
  "working",
  "offered",
  "agreed",
  "doing",
  "done",
] as const;
type Phase = (typeof PHASES)[number];

interface Beat {
  phase: Phase;
  /** Which of the job's steps it is on. */
  step: number;
  ms: number;
}

/** A job from its first text to its last. Short: the texts stay up to be read while the next thing happens. */
function beatsOf({ ask, steps }: Story): readonly Beat[] {
  const work = steps.map(
    (_, step): Beat => ({ phase: "working", step, ms: 750 }),
  );
  return [
    ...(ask === null
      ? []
      : [{ phase: "asked", step: 0, ms: 450 } satisfies Beat]),
    ...work,
    { phase: "offered", step: 0, ms: 1700 },
    { phase: "agreed", step: 0, ms: 350 },
    { phase: "doing", step: 0, ms: 850 },
    { phase: "done", step: 0, ms: 2400 },
  ];
}

interface State {
  index: number;
  /** Counts every job played, so one played again starts afresh. */
  run: number;
  beat: number;
  /** The jobs follow each other until a visitor picks one. */
  isAuto: boolean;
}

type Action =
  | { type: "next"; canMoveOn: boolean }
  | { type: "pick"; index: number };

const START: State = {
  index: 0,
  run: 0,
  beat: 0,
  isAuto: true,
};

function open(state: State, index: number): State {
  return { ...state, index, run: state.run + 1, beat: 0 };
}

function reduce(state: State, action: Action): State {
  const beats = beatsOf(STORIES[state.index]);
  switch (action.type) {
    case "next":
      if (state.beat < beats.length - 1)
        return { ...state, beat: state.beat + 1 };
      return action.canMoveOn
        ? open(state, (state.index + 1) % STORIES.length)
        : state;
    case "pick":
      return { ...open(state, action.index), isAuto: false };
    default: {
      const unhandled: never = action;
      return unhandled;
    }
  }
}

export interface StoryProgress {
  story: Story;
  run: number;
  /** What GAIA is busy with, whether or not it is waiting for you. */
  work: MascotActivity;
  isPlaying: boolean;
  /** Whether the story has got as far as `phase`. */
  has: (phase: Phase) => boolean;
  pick: (index: number) => void;
}

/** Plays the jobs one after another while the stage is on screen; it stops moving on once a visitor picks one. */
export function useStories(
  stageRef: RefObject<HTMLElement | null>,
): StoryProgress {
  const [state, dispatch] = useReducer(reduce, START);
  const [isSeen, setIsSeen] = useState(false);
  const { index, run, beat, isAuto } = state;
  const story = STORIES[index];
  const { phase, step, ms } = beatsOf(story)[beat];

  useEffect(() => {
    const node = stageRef.current;
    if (!node) return;
    const observer = new IntersectionObserver(
      ([entry]) => setIsSeen(entry.isIntersecting),
      { threshold: 0.3 },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [stageRef]);

  // index and beat restart the clock, as two beats can last as long
  useEffect(() => {
    if (!isSeen || (phase === "done" && !isAuto)) return;
    const isCalm = window.matchMedia("(prefers-reduced-motion: reduce)");
    const timer = setTimeout(
      () => dispatch({ type: "next", canMoveOn: !isCalm.matches }),
      ms,
    );
    return () => clearTimeout(timer);
  }, [isSeen, isAuto, phase, ms, index, beat]);

  const has = (wanted: Phase) =>
    PHASES.indexOf(phase) >= PHASES.indexOf(wanted);
  return {
    story,
    run,
    work: has("doing") ? story.finishing : story.steps[step],
    isPlaying: isSeen,
    has,
    pick: (next) => dispatch({ type: "pick", index: next }),
  };
}

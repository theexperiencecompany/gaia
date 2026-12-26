"use client";

import { DEFAULT_MASCOT } from "@shared/mascot/options";
import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import { useEffect, useRef, useState } from "react";
import { Mascot } from "@/features/mascot/components/Mascot";

const RESTING: HandsFullActivity = { state: "idle" };
/** Every so many clicks it is delighted: hearts one time, confetti the next. */
const CLICKS_PER_TREAT = 4;
const TREATS: readonly HandsFullActivity[] = [
  { state: "love", mood: "hearts" },
  { state: "celebrating", mood: "stars" },
];
const TREAT_MS = 2600;

interface HomeGaiaProps {
  /** The ball's width in pixels. */
  size: number;
  /** What it does; keep its identity between renders. */
  activity?: HandsFullActivity;
  /** On screen when the page opens. */
  isFirst?: boolean;
}

/** The homepage's own GAIA, alive: click it and it answers. */
export function HomeGaia({
  size,
  activity = RESTING,
  isFirst = false,
}: Readonly<HomeGaiaProps>) {
  const clicksRef = useRef(0);
  const [treat, setTreat] = useState<HandsFullActivity | null>(null);

  useEffect(() => {
    if (!treat) return;
    const over = setTimeout(() => setTreat(null), TREAT_MS);
    return () => clearTimeout(over);
  }, [treat]);

  const poke = () => {
    clicksRef.current += 1;
    // Never with its hands full.
    if (activity.app || clicksRef.current % CLICKS_PER_TREAT !== 0) return;
    const treats = clicksRef.current / CLICKS_PER_TREAT;
    setTreat(TREATS[(treats - 1) % TREATS.length]);
  };

  return (
    <Mascot
      look={DEFAULT_MASCOT}
      size={size}
      isAlive
      isFirst={isFirst}
      activity={treat ?? activity}
      pokeLabel="Say hi to GAIA"
      onPoke={poke}
    />
  );
}

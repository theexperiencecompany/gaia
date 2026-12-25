"use client";

import type { Gaze } from "@shared/mascot/act.types";
import { figureBox } from "@shared/mascot/figure";
import type { MascotLook } from "@shared/mascot/options";
import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import { useReducedMotion } from "motion/react";
import nextDynamic from "next/dynamic";
import { useMemo, useRef, useState } from "react";
import { MascotStill } from "@/features/mascot/components/MascotStill";

const MascotCanvas = nextDynamic(
  () =>
    import("@/features/mascot/components/MascotCanvas").then(
      ({ MascotCanvas: Canvas }) => Canvas,
    ),
  { ssr: false },
);

const RESTING: HandsFullActivity = { state: "idle" };

interface MascotProps {
  look: MascotLook;
  /** The ball's width in pixels; hats, props and weather reach past it without taking room. */
  size: number;
  /** Whether it moves, or is a picture of itself: a page has one or two alive at a time. */
  isAlive?: boolean;
  /** What it does; keep its identity between renders. */
  activity?: HandsFullActivity;
  /** Where it looks; left out, it follows the pointer. */
  gaze?: Gaze | undefined;
  /** Names a click on it for a screen reader, and lets it be clicked. */
  pokeLabel?: string | undefined;
}

/** A GAIA in a look: a still first, then alive in the same place. It stays still for people who ask for less motion. */
export function Mascot({
  look,
  size,
  isAlive = false,
  activity = RESTING,
  gaze,
  pokeLabel,
}: Readonly<MascotProps>) {
  const isCalm = useReducedMotion() ?? false;
  const moves = isAlive && !isCalm;
  const [isAwake, setIsAwake] = useState(false);
  const ballRef = useRef<HTMLDivElement>(null);
  const box = useMemo(() => figureBox(size), [size]);
  return (
    <div
      ref={ballRef}
      className="relative shrink-0 select-none"
      style={{ width: size, height: size }}
    >
      {!(moves && isAwake) && <MascotStill look={look} size={size} />}
      {moves && (
        <MascotCanvas
          look={look}
          activity={activity}
          gaze={gaze}
          pokeLabel={pokeLabel}
          box={box}
          onShown={() => setIsAwake(true)}
          ballRef={ballRef}
        />
      )}
    </div>
  );
}

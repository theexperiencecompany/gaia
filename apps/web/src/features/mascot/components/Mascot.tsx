"use client";

import type { Gaze } from "@shared/mascot/act.types";
import { figureBox } from "@shared/mascot/figure";
import type { MascotLook } from "@shared/mascot/options";
import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import { useInView, useReducedMotion } from "motion/react";
import nextDynamic from "next/dynamic";
import { type ReactNode, useMemo, useRef, useState } from "react";
import { MascotStill } from "@/features/mascot/components/MascotStill";
import type { BallPlace } from "@/features/mascot/hooks/useThrow";
import { cn } from "@/lib/utils";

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
  /** Hears every face it puts on, by the animated file's own name. */
  onFeeling?: ((mood: string) => void) | undefined;
  /** Names a click on it for a screen reader, and lets it be clicked. */
  pokeLabel?: string | undefined;
  /** Hears a click on it, though not the end of a throw. */
  onPoke?: () => void;
  /** It can be picked up and thrown across the page; it rolls back by itself. */
  canThrow?: boolean;
  /** Where it is while it is carried or flying, for what goes along with it. */
  onMove?: (place: BallPlace) => void;
  /** Over the ball, inside what is picked up. */
  children?: ReactNode;
}

/** A GAIA in a look: a still first, then alive in the same place. It stays still for people who ask for less motion. */
export function Mascot({
  look,
  size,
  isAlive = false,
  activity = RESTING,
  gaze,
  onFeeling,
  pokeLabel,
  onPoke,
  canThrow = false,
  onMove,
  children,
}: Readonly<MascotProps>) {
  const isCalm = useReducedMotion() ?? false;
  const [isAwake, setIsAwake] = useState(false);
  const ballRef = useRef<HTMLDivElement>(null);
  // One further down the page is only woken when it is nearly reached.
  const isNear = useInView(ballRef, { once: true, margin: "50%" });
  const moves = isAlive && !isCalm && isNear;
  const box = useMemo(() => figureBox(size), [size]);
  return (
    <div
      ref={ballRef}
      className={cn(
        "relative shrink-0 select-none",
        canThrow && "z-10 touch-none",
      )}
      style={{ width: size, height: size }}
    >
      {!(moves && isAwake) && <MascotStill look={look} size={size} />}
      {moves && (
        <MascotCanvas
          look={look}
          activity={activity}
          gaze={gaze}
          onFeeling={onFeeling}
          pokeLabel={pokeLabel}
          onPoke={onPoke}
          box={box}
          onShown={() => setIsAwake(true)}
          ballRef={ballRef}
          size={size}
          canThrow={canThrow}
          onMove={onMove}
        />
      )}
      {children}
    </div>
  );
}

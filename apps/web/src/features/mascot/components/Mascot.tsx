"use client";

import { useReducedMotion } from "motion/react";
import nextDynamic from "next/dynamic";
import Image from "next/image";
import { useMemo, useState } from "react";
import { figureBox } from "@/features/mascot/config/figure";
import type { MascotLook } from "@/features/mascot/config/mascot";
import { useMascotStill } from "@/features/mascot/hooks/useMascotStill";
import type { MascotActivity } from "@/features/mascot/utils/mascotState";
import { cn } from "@/lib/utils";

const MascotCanvas = nextDynamic(
  () =>
    import("@/features/mascot/components/MascotCanvas").then((m) => ({
      default: m.MascotCanvas,
    })),
  { ssr: false },
);

const RESTING: MascotActivity = { state: "idle" };

interface MascotProps {
  look: MascotLook;
  /** The ball's width in pixels; hats, props and weather reach past it without taking room. */
  size: number;
  /** Whether it moves, or is a picture of itself: a page has one or two alive at a time. */
  isAlive?: boolean;
  activity?: MascotActivity;
  /** Names a click on it for a screen reader, and lets it be clicked. */
  pokeLabel?: string;
  className?: string;
}

/** A GAIA in a look: a still first, then alive in the same place. */
export function Mascot({
  look,
  size,
  isAlive = false,
  activity = RESTING,
  pokeLabel,
  className,
}: MascotProps) {
  const [isAwake, setIsAwake] = useState(false);
  const still = useMascotStill(look, !(isAlive && isAwake));
  const isCalm = useReducedMotion() ?? false;
  const box = useMemo(() => figureBox(size), [size]);

  return (
    <div
      className={cn("relative shrink-0 select-none", className)}
      style={{ width: size, height: size }}
    >
      {still && (
        // A still can be a data URL drawn in the browser, already its final size.
        <Image
          src={still}
          alt=""
          width={Math.round(box.width)}
          height={Math.round(box.height)}
          unoptimized
          draggable={false}
          className={cn("pointer-events-none absolute max-w-none")}
          style={box}
        />
      )}
      {isAlive && !isCalm && (
        <MascotCanvas
          look={look}
          activity={activity}
          pokeLabel={pokeLabel}
          box={box}
          onReady={() => setIsAwake(true)}
        />
      )}
    </div>
  );
}

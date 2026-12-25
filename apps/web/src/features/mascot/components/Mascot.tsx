"use client";

import { figureBox } from "@shared/mascot/figure";
import type { MascotLook } from "@shared/mascot/options";
import type { MascotActivity } from "@shared/mascot/state";
import { useReducedMotion } from "motion/react";
import nextDynamic from "next/dynamic";
import Image from "next/image";
import { type ReactNode, useMemo, useRef, useState } from "react";
import { preload } from "react-dom";
import { MASCOT_FILE_URL, RIVE_WASM_URL } from "@/features/mascot/config/files";
import { useMascotStill } from "@/features/mascot/hooks/useMascotStill";
import type { BallPlace } from "@/features/mascot/hooks/useThrow";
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
  /** Hears a click on it, though not the end of a throw. */
  onPoke?: () => void;
  /** It can be picked up and thrown across the page; it rolls back by itself. */
  canThrow?: boolean;
  /** Where it is while it is carried or flying, for what goes along with it. */
  onMove?: (place: BallPlace) => void;
  className?: string;
  /** Over the ball, inside what is picked up: pressing it also picks GAIA up. */
  children?: ReactNode;
}

/** Start on the animation's files with the page, not once its code has arrived. */
function preloadMascot() {
  for (const url of [RIVE_WASM_URL, MASCOT_FILE_URL])
    preload(url, { as: "fetch", crossOrigin: "anonymous" });
}

/** A GAIA in a look: a still first, then alive in the same place. */
export function Mascot({
  look,
  size,
  isAlive = false,
  activity = RESTING,
  pokeLabel,
  onPoke,
  canThrow = false,
  onMove,
  className,
  children,
}: MascotProps) {
  const [isAwake, setIsAwake] = useState(false);
  if (isAlive) preloadMascot();
  const still = useMascotStill(look, !(isAlive && isAwake));
  const isCalm = useReducedMotion() ?? false;
  const ballRef = useRef<HTMLDivElement>(null);
  const box = useMemo(() => figureBox(size), [size]);

  return (
    <div
      ref={ballRef}
      className={cn(
        "relative shrink-0 select-none",
        canThrow && "z-10 touch-none",
        className,
      )}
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
          // The first thing seen of a living one, so it must not wait its turn.
          loading={isAlive ? "eager" : "lazy"}
          fetchPriority={isAlive ? "high" : "auto"}
          draggable={false}
          className="pointer-events-none absolute max-w-none"
          style={{
            left: box.left,
            top: box.top,
            width: box.width,
            height: box.height,
          }}
        />
      )}
      {isAlive && !isCalm && (
        <MascotCanvas
          look={look}
          activity={activity}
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

"use client";

import { useCallback, useRef, useState } from "react";
import type { BallPlace } from "@/features/mascot/hooks/useThrow";
import { usePixelField } from "@/features/not-found/hooks/usePixelField";
import { StageMascot } from "./StageMascot";

const DEAD_EYES =
  "##...##....##...##/.##.##......##.##./..###........###../.##.##......##.##./##...##....##...##";

/** The 4s are loose pixels: a pointer or a thrown GAIA scatters them, and they find their way back. */
export function PixelScene({ scale }: Readonly<{ scale: number }>) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [isStirred, setIsStirred] = useState(false);
  const bump = usePixelField(canvasRef, scale, setIsStirred);
  const onMove = useCallback((place: BallPlace) => bump(place), [bump]);

  return (
    <>
      <canvas
        ref={canvasRef}
        aria-hidden
        className="pointer-events-none absolute inset-0 size-full"
      />
      <StageMascot
        scale={scale}
        // Someone is here after all: it wakes until everything is back in place.
        activity={
          isStirred
            ? { state: "idle", mood: "surprised" }
            : { state: "idle", pixels: DEAD_EYES }
        }
        onMove={onMove}
      />
    </>
  );
}

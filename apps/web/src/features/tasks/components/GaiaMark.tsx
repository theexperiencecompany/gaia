"use client";

import { MascotStill } from "@/features/mascot/components/MascotStill";
import { useMascot } from "@/features/mascot/hooks/useMascot";

/** What it wears reaches past its ball, so the ball is a little smaller than the room it has. */
const BALL_SHARE = 0.86;

/** The user's own GAIA, wherever it says or does something. */
export function GaiaMark({ size }: { size: number }) {
  const ball = Math.round(size * BALL_SHARE);
  return (
    <span
      className="flex shrink-0 items-center justify-center"
      style={{ width: size, height: size }}
    >
      <span className="relative" style={{ width: ball, height: ball }}>
        <MascotStill look={useMascot()} size={ball} />
      </span>
    </span>
  );
}

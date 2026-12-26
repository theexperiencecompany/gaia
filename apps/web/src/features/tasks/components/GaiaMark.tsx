"use client";

import type { MascotLook } from "@shared/mascot/options";

import { MascotStill } from "@/features/mascot/components/MascotStill";
import { useMascot } from "@/features/mascot/hooks/useMascot";
import {
  CATEGORY_LOOKS,
  type TaskCategory,
} from "@/features/tasks/model/categoryLooks";

/** What it wears reaches past its ball, so the ball is a little smaller than the room it has. */
const BALL_SHARE = 0.86;

function Still({ look, size }: { look: MascotLook; size: number }) {
  const ball = Math.round(size * BALL_SHARE);
  return (
    <span
      className="flex shrink-0 items-center justify-center"
      style={{ width: size, height: size }}
    >
      <span className="relative" style={{ width: ball, height: ball }}>
        <MascotStill look={look} size={ball} />
      </span>
    </span>
  );
}

/** The user's own GAIA, wherever it says or does something. */
export function GaiaMark({ size }: { size: number }) {
  return <Still look={useMascot()} size={size} />;
}

/** The GAIA that stands for one category of tasks. */
export function CategoryGaia({
  category,
  size,
}: {
  category: TaskCategory;
  size: number;
}) {
  return <Still look={CATEGORY_LOOKS[category]} size={size} />;
}

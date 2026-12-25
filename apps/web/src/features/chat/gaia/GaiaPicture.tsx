"use client";

import { MascotStill } from "@/features/mascot/components/MascotStill";
import { useMascot } from "@/features/mascot/hooks/useMascot";
import { SLOT_SIZES } from "./slots";

/** The user's own GAIA standing still, beside what it said earlier. */
export function GaiaPicture({
  size = SLOT_SIZES.reply,
}: Readonly<{ size?: number }>) {
  const look = useMascot();
  return (
    <div className="relative" style={{ width: size, height: size }}>
      <MascotStill look={look} size={size} />
    </div>
  );
}

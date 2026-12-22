"use client";

import { useMascotActivity } from "@/features/mascot/components/MascotActivityProvider";
import { MyMascot } from "@/features/mascot/components/MyMascot";
import { AVATAR_BALL_PX } from "@/features/mascot/config/mascot";

/** The user's GAIA at work, beside the line that says what it is doing. */
export function WorkingMascot() {
  return (
    <MyMascot
      size={AVATAR_BALL_PX}
      isAlive
      activity={useMascotActivity() ?? undefined}
      className="my-3"
    />
  );
}

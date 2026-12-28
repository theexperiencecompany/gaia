"use client";

import { MascotMenu } from "@/features/mascot/components/MascotMenu";
import { MascotStill } from "@/features/mascot/components/MascotStill";
import { SLOT_SIZES } from "./slots";
import { useChatLook } from "./useChatLook";

/** The user's own GAIA standing still, beside what it said earlier. */
export function GaiaPicture({
  size = SLOT_SIZES.reply,
}: Readonly<{ size?: number }>) {
  const look = useChatLook();
  return (
    <MascotMenu>
      <div className="relative" style={{ width: size, height: size }}>
        <MascotStill look={look} size={size} />
      </div>
    </MascotMenu>
  );
}

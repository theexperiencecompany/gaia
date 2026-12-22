"use client";

import { Mascot } from "@/features/mascot/components/Mascot";
import { useMascotActivity } from "@/features/mascot/components/MascotActivityProvider";
import { MyMascot } from "@/features/mascot/components/MyMascot";
import { AVATAR_BALL_PX } from "@/features/mascot/config/mascot";
import { useMascot } from "@/features/mascot/hooks/useMascot";

interface ChatAvatarMascotProps {
  /** Whether it is beside the newest thing it said: that one is alive. */
  isNewest: boolean;
}

/** The user's GAIA beside what it said. Outside a chat (onboarding) it is only a picture. */
export function ChatAvatarMascot({ isNewest }: ChatAvatarMascotProps) {
  const activity = useMascotActivity();
  const mascot = useMascot();
  if (!activity) return <Mascot look={mascot} size={AVATAR_BALL_PX} />;
  return (
    <MyMascot
      size={AVATAR_BALL_PX}
      isAlive={isNewest}
      activity={isNewest ? activity : undefined}
    />
  );
}

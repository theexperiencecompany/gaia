"use client";

import { Mascot } from "@/features/mascot/components/Mascot";
import { MascotMenu } from "@/features/mascot/components/MascotMenu";
import { useMascot } from "@/features/mascot/hooks/useMascot";
import type { MascotActivity } from "@/features/mascot/utils/mascotState";

interface MyMascotProps {
  size: number;
  isAlive?: boolean;
  activity?: MascotActivity;
  className?: string;
}

/** The user's own GAIA: click it to play with it, right-click it for its menu. */
export function MyMascot({
  size,
  isAlive,
  activity,
  className,
}: MyMascotProps) {
  const mascot = useMascot();
  return (
    <MascotMenu>
      {/* The menu's trigger: the ball's own square, so a right-click beside it stays the page's. */}
      <div className={className}>
        <Mascot
          look={mascot}
          size={size}
          isAlive={isAlive}
          activity={activity}
          pokeLabel={`Say hi to ${mascot.name}`}
        />
      </div>
    </MascotMenu>
  );
}

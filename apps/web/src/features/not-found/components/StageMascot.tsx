import { type ReactNode, useCallback, useState } from "react";
import { Mascot } from "@/features/mascot/components/Mascot";
import { DEFAULT_MASCOT } from "@/features/mascot/config/mascot";
import type { BallPlace } from "@/features/mascot/hooks/useThrow";
import type { MascotActivity } from "@/features/mascot/utils/mascotState";
import { BALL, BOARD } from "@/features/not-found/config/stage";
import { usePokedMood } from "@/features/not-found/hooks/usePokedMood";

interface StageMascotProps {
  scale: number;
  activity: MascotActivity;
  onMove?: (place: BallPlace) => void;
  /** What lies over the ball and goes where it goes. */
  children?: ReactNode;
}

/** GAIA as the 0: it can be clicked, stroked and thrown. */
export function StageMascot({
  scale,
  activity,
  onMove,
  children,
}: Readonly<StageMascotProps>) {
  const { mood, poke } = usePokedMood();
  const [isAway, setIsAway] = useState(false);
  const move = useCallback(
    (place: BallPlace) => {
      setIsAway(place.x !== 0 || place.y !== 0);
      onMove?.(place);
    },
    [onMove],
  );
  // Carried or thrown it makes faces of its own, which a given mood would hide.
  const feeling = isAway ? undefined : (mood ?? activity.mood);
  // Pixels stand in for its eyes, so any other face puts them away.
  const pixels = isAway || mood ? undefined : activity.pixels;

  return (
    <div
      className="absolute top-1/2 left-1/2 -translate-1/2"
      style={{ marginTop: (BALL.y - BOARD.height / 2) * scale }}
    >
      <Mascot
        look={DEFAULT_MASCOT}
        size={BALL.size * scale}
        isAlive
        canThrow
        activity={{ ...activity, mood: feeling, pixels }}
        onPoke={poke}
        pokeLabel="Say hi to GAIA"
        onMove={move}
      >
        {children}
      </Mascot>
    </div>
  );
}

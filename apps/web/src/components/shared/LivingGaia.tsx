"use client";

import { type ReactNode, useEffect, useMemo, useState } from "react";
import { LIVING_POSES, type PagePose } from "@/config/livingPoses";
import { Mascot } from "@/features/mascot/components/Mascot";

/** As long as the animation itself keeps the face a click gives it. */
const REACTION_MS = 4000;

interface LivingGaiaProps {
  pose: PagePose;
  /** The height the pose's picture is drawn at, in pixels. */
  height: number;
  /** The picture itself, shown until the living one has settled into the same pose. */
  still: ReactNode;
}

/** The GAIA of a page's title, alive: it does its act, follows the pointer, and pulls a face of its own when clicked. */
export function LivingGaia({ pose, height, still }: Readonly<LivingGaiaProps>) {
  const { ball, look, activity, reaction } = LIVING_POSES[pose];
  const [pokes, setPokes] = useState(0);
  const [isReacting, setIsReacting] = useState(false);

  useEffect(() => {
    if (pokes === 0) return;
    setIsReacting(true);
    const over = setTimeout(() => setIsReacting(false), REACTION_MS);
    return () => clearTimeout(over);
  }, [pokes]);

  const doing = useMemo(
    () => (isReacting ? { ...activity, mood: reaction } : activity),
    [isReacting, activity, reaction],
  );
  const left = ball.left * height;
  const top = ball.top * height;
  return (
    <div className="absolute" style={{ left, top }}>
      <Mascot
        look={look}
        size={ball.size * height}
        isAlive
        isFirst
        settles
        activity={doing}
        pokeLabel="Say hi to GAIA"
        onPoke={() => setPokes((n) => n + 1)}
        still={
          <div className="absolute" style={{ left: -left, top: -top }}>
            {still}
          </div>
        }
      />
    </div>
  );
}

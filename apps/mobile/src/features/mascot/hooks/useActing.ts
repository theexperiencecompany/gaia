import { useCallback, useEffect, useState } from "react";
import { type Actor, createActor, type MascotReaction } from "../lib/actor";
import type { Place } from "../place";

/** How far from GAIA a touch has it looking as far as it can. */
const FULL_LOOK = { x: 150, y: 220 };

export interface Touched {
  pageX: number;
  pageY: number;
}

export type Reacts = (
  reaction: MascotReaction | readonly MascotReaction[],
  touch?: Touched,
) => void;

const clamp = (value: number) => Math.max(-1, Math.min(1, value));

/** A GAIA that answers what a person does on a screen, looking first at where they touched. */
export function useActing(
  { x, y }: Place,
  slowness = 1,
): { actor: Actor; react: Reacts } {
  const [actor] = useState(() => createActor(slowness));
  useEffect(() => actor.stop, [actor]);
  const react = useCallback<Reacts>(
    (reaction, touch) => {
      actor.react(...("ms" in reaction ? [reaction] : reaction));
      if (touch)
        actor.lookAt({
          x: clamp((touch.pageX - x) / FULL_LOOK.x),
          y: clamp((touch.pageY - y) / FULL_LOOK.y),
        });
    },
    [actor, x, y],
  );
  return { actor, react };
}

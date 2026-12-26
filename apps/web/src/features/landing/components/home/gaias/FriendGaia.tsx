"use client";

import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import Image from "next/image";
import { useEffect, useMemo, useState } from "react";
import type { Skin } from "@/features/landing/components/home/gaias/skins";
import { WakingGaia } from "@/features/landing/components/home/gaias/WakingGaia";

const PLAIN: HandsFullActivity = { state: "idle" };
/** As long as the animation keeps the face a click gives it; then the mood comes back. */
const FACE_MS = 4000;

/** Each plain colour and the mood it is in. Their pictures are in public/images/landing/friends, taken of the living ones. */
const MOODS = {
  violet: "hearts",
  mint: "wink",
  coral: "beam",
  sunshine: "stars",
  bubblegum: "squeezed",
  sky: "surprised",
  lime: "cheeky",
  cherry: "excited",
  lavender: "relieved",
} as const satisfies Partial<Record<Skin, string>>;

export type Friend = keyof typeof MOODS;

/** Another person's GAIA, in one plain colour and a mood of its own. */
export function FriendGaia({
  friend,
  size,
}: Readonly<{ friend: Friend; size: number }>) {
  const mood = MOODS[friend];
  const [pokes, setPokes] = useState(0);
  const [isPoked, setIsPoked] = useState(false);
  const look = useMemo(
    () => ({ skin: friend, eye_style: "smooth" as const }),
    [friend],
  );
  const feeling = useMemo<HandsFullActivity>(
    () => ({ state: "idle", mood }),
    [mood],
  );

  // A given mood hides the face a click pulls, so it is put away for a moment.
  useEffect(() => {
    if (pokes === 0) return;
    setIsPoked(true);
    const over = setTimeout(() => setIsPoked(false), FACE_MS);
    return () => clearTimeout(over);
  }, [pokes]);

  return (
    <WakingGaia
      look={look}
      activity={isPoked ? PLAIN : feeling}
      size={size}
      label={`Say hi to the ${friend} GAIA`}
      onPoke={() => setPokes((n) => n + 1)}
      still={
        <Image
          src={`/images/landing/friends/${friend}.webp`}
          alt=""
          width={320}
          height={320}
          sizes={`${size}px`}
          draggable={false}
          className="pointer-events-none absolute inset-0 size-full"
        />
      }
    />
  );
}

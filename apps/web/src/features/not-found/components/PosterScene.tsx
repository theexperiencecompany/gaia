"use client";

import { useState } from "react";
import { POSTERS } from "@/features/not-found/config/stage";
import { Board } from "./Board";
import { HeldArea } from "./HeldProp";
import { StageMascot } from "./StageMascot";

/** GAIA with a missing poster. It has a few. */
export function PosterScene({ scale }: Readonly<{ scale: number }>) {
  const [shown, setShown] = useState(0);
  const { src, mood } = POSTERS[shown % POSTERS.length];

  return (
    <>
      <Board scale={scale} />
      <StageMascot
        scale={scale}
        activity={{ state: "idle", paper: { src, size: 232, mood } }}
      >
        <HeldArea
          scale={scale}
          src={src}
          width={212}
          height={184}
          y={150}
          label="Show the next poster"
          onPress={() => setShown((n) => n + 1)}
        />
      </StageMascot>
      {/* Loaded ahead, so the next one is there when it is flipped to. */}
      {POSTERS.map((poster) => (
        <link key={poster.src} rel="preload" as="image" href={poster.src} />
      ))}
    </>
  );
}

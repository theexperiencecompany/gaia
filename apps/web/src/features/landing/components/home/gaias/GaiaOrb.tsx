"use client";

import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import { useMemo, useState } from "react";
import { useDealtSkins } from "@/features/landing/components/home/gaias/DealtSkins";
import { nextSkin } from "@/features/landing/components/home/gaias/skins";
import { WakingGaia } from "@/features/landing/components/home/gaias/WakingGaia";
import { MascotStill } from "@/features/mascot/components/MascotStill";

const RESTING: HandsFullActivity = { state: "idle" };

interface GaiaOrbProps {
  /** Its place in the visit's order of skins. */
  turn: number;
  /** The ball's width in pixels. */
  size: number;
}

/** Somebody's GAIA, in the skin the page dealt it; each click puts it in another. */
export function GaiaOrb({ turn, size }: Readonly<GaiaOrbProps>) {
  const skins = useDealtSkins();
  const [skin, setSkin] = useState(skins[turn % skins.length]);
  const look = useMemo(() => ({ skin, eye_style: "smooth" as const }), [skin]);
  return (
    <WakingGaia
      look={look}
      activity={RESTING}
      size={size}
      label="Give this GAIA another look"
      onPoke={() => setSkin(nextSkin(skin))}
      still={<MascotStill look={look} size={size} loading="lazy" />}
    />
  );
}

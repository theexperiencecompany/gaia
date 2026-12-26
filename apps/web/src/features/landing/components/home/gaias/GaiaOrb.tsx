"use client";

import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import { useMemo, useState } from "react";
import { DealtTo } from "@/features/landing/components/home/gaias/DealSkins";
import {
  nextSkin,
  type Skin,
  useDealtSkins,
} from "@/features/landing/components/home/gaias/skins";
import { WakingGaia } from "@/features/landing/components/home/gaias/WakingGaia";
import { MascotStill } from "@/features/mascot/components/MascotStill";

const RESTING: HandsFullActivity = { state: "idle" };

interface GaiaOrbProps {
  /** Its place in the visit's order of skins. */
  turn: number;
  /** The ball's width in pixels. */
  size: number;
}

/** Somebody's GAIA, in another skin on every load and after every click. */
export function GaiaOrb({ turn, size }: Readonly<GaiaOrbProps>) {
  const skins = useDealtSkins();
  const [picked, setPicked] = useState<Skin | null>(null);
  const skin = picked ?? skins[turn % skins.length];
  const look = useMemo(() => ({ skin, eye_style: "smooth" as const }), [skin]);
  return (
    <div style={{ width: size, height: size }}>
      <WakingGaia
        look={look}
        activity={RESTING}
        size={size}
        label="Give this GAIA another look"
        onPoke={() => setPicked(nextSkin(skin))}
        still={<MascotStill look={look} size={size} loading="lazy" />}
      />
      <DealtTo turn={turn} />
    </div>
  );
}

"use client";

import { figureBox } from "@shared/mascot/figure";
import type { MascotActivity } from "@shared/mascot/state";
import { lazy, Suspense, useMemo, useRef, useState } from "react";
import { Press } from "@/components/card-kit/press";
import { DealtTo } from "@/features/landing/components/home/gaias/DealSkins";
import {
  nextSkin,
  type Skin,
  useDealtSkins,
} from "@/features/landing/components/home/gaias/skins";
import { useOnlyOneAwake } from "@/features/landing/components/home/gaias/useOnlyOneAwake";
import { MascotStill } from "@/features/mascot/components/MascotStill";
import { bounce } from "@/lib/bounce";

// Only a pointer brings one to life, so the page never pays for a crowd.
const MascotCanvas = lazy(() =>
  import("@/features/mascot/components/MascotCanvas").then((m) => ({
    default: m.MascotCanvas,
  })),
);

const RESTING: MascotActivity = { state: "idle" };
const LABEL = "Give this GAIA another look";

interface GaiaOrbProps {
  /** Its place in the visit's order of skins. */
  turn: number;
  /** The ball's width in pixels. */
  size: number;
}

/** Somebody's GAIA, in another skin on every load. */
export function GaiaOrb({ turn, size }: Readonly<GaiaOrbProps>) {
  const skins = useDealtSkins();
  return (
    <div style={{ width: size, height: size }}>
      <Orb dealt={skins[turn % skins.length]} size={size} />
      <DealtTo turn={turn} />
    </div>
  );
}

/** It wakes up when pointed at, and a click makes it bounce into another skin. */
function Orb({ dealt, size }: Readonly<{ dealt: Skin; size: number }>) {
  const ballRef = useRef<HTMLDivElement>(null);
  const [picked, setPicked] = useState<Skin | null>(null);
  const skin = picked ?? dealt;
  const [isAwake, wake] = useOnlyOneAwake();
  const [isShown, setIsShown] = useState(false);
  const look = useMemo(() => ({ skin, eye_style: "smooth" as const }), [skin]);
  const box = useMemo(() => figureBox(size), [size]);

  const change = () => {
    setPicked(nextSkin(skin));
    bounce(ballRef.current);
  };

  const wakeUp = () => {
    setIsShown(false);
    wake();
  };

  const button = (
    <Press
      aria-label={LABEL}
      className="absolute inset-0 cursor-pointer rounded-full outline-accent"
      // A finger's tap must land on this same button, so it only wakes afterwards.
      onPointerEnter={(event) => {
        if (event.pointerType === "mouse" && !isAwake) wakeUp();
      }}
      onPress={() => {
        change();
        if (!isAwake) wakeUp();
      }}
    />
  );

  return (
    <div
      ref={ballRef}
      className="pointer-events-auto relative shrink-0 select-none"
      style={{ width: size, height: size }}
    >
      {!(isAwake && isShown) && (
        <MascotStill look={look} size={size} loading="lazy" />
      )}
      {/* Until its living self has arrived to be clicked, this button still is. */}
      <Suspense fallback={button}>
        {isAwake ? (
          <MascotCanvas
            look={look}
            activity={RESTING}
            pokeLabel={LABEL}
            onPoke={change}
            box={box}
            onShown={() => setIsShown(true)}
            ballRef={ballRef}
            size={size}
          />
        ) : (
          button
        )}
      </Suspense>
    </div>
  );
}

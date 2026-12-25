"use client";

import { figureBox } from "@shared/mascot/figure";
import type { MascotActivity } from "@shared/mascot/state";
import dynamic from "next/dynamic";
import Image from "next/image";
import { useMemo, useRef, useState } from "react";
import { Press } from "@/components/card-kit/press";
import {
  nextSkin,
  type Skin,
  skinPicture,
  useDealtSkins,
} from "@/features/landing/components/home/gaias/skins";
import { useOnlyOneAwake } from "@/features/landing/components/home/gaias/useOnlyOneAwake";

// Only a pointer brings one to life, so the page never pays for a crowd.
const MascotCanvas = dynamic(
  () =>
    import("@/features/mascot/components/MascotCanvas").then((m) => ({
      default: m.MascotCanvas,
    })),
  { ssr: false },
);

const RESTING: MascotActivity = { state: "idle" };
const LABEL = "Give this GAIA another look";
/** How much of a skin's picture its ball fills. */
const BALL_SHARE = 262 / 320;
const BOUNCE: Keyframe[] = [
  { transform: "none", easing: "ease-out" },
  { transform: "translateY(4%) scale(1.1, 0.88)", offset: 0.14 },
  { transform: "translateY(-34%) scale(0.95, 1.06)", offset: 0.42 },
  { transform: "translateY(2%) scale(1.07, 0.93)", offset: 0.7 },
  { transform: "translateY(-7%)", offset: 0.85 },
  { transform: "none" },
];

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
      {skins && (
        <div className="animate-in transition-none duration-500 fade-in zoom-in-75 motion-reduce:animate-none">
          <Orb initialSkin={skins[turn % skins.length]} size={size} />
        </div>
      )}
    </div>
  );
}

/** It wakes up when pointed at, and a click makes it bounce into another skin. */
function Orb({
  initialSkin,
  size,
}: Readonly<{ initialSkin: Skin; size: number }>) {
  const ballRef = useRef<HTMLDivElement>(null);
  const [skin, setSkin] = useState(initialSkin);
  const [isAwake, wake] = useOnlyOneAwake();
  const [isShown, setIsShown] = useState(false);
  const look = useMemo(() => ({ skin, eye_style: "smooth" as const }), [skin]);
  const box = useMemo(() => figureBox(size), [size]);
  const picture = size / BALL_SHARE;

  const change = () => {
    setSkin(nextSkin(skin));
    if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches)
      ballRef.current?.animate(BOUNCE, { duration: 620 });
  };

  const wakeUp = () => {
    setIsShown(false);
    wake();
  };

  return (
    <div
      ref={ballRef}
      className="pointer-events-auto relative shrink-0 select-none"
      style={{ width: size, height: size }}
    >
      {!(isAwake && isShown) && (
        <Image
          src={skinPicture(skin)}
          alt=""
          width={320}
          height={320}
          draggable={false}
          className="absolute max-w-none"
          style={{
            width: picture,
            height: picture,
            left: (size - picture) / 2,
            top: (size - picture) / 2,
          }}
        />
      )}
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
          canThrow={false}
        />
      ) : (
        <Press
          aria-label={LABEL}
          className="absolute inset-0 cursor-pointer rounded-full outline-accent"
          // A finger's tap must land on this same button, so it only wakes afterwards.
          onPointerEnter={(event) => {
            if (event.pointerType === "mouse") wakeUp();
          }}
          onPress={() => {
            change();
            wakeUp();
          }}
        />
      )}
    </div>
  );
}

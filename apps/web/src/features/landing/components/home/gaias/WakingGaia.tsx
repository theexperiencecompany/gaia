"use client";

import { figureBox } from "@shared/mascot/figure";
import type { MascotLook } from "@shared/mascot/options";
import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import {
  lazy,
  type ReactNode,
  Suspense,
  useMemo,
  useRef,
  useState,
} from "react";
import { Press } from "@/components/card-kit/press";
import { useOnlyOneAwake } from "@/features/landing/components/home/gaias/useOnlyOneAwake";
import { bounce } from "@/lib/bounce";

// Only a pointer brings one to life, so the page never pays for a crowd.
const MascotCanvas = lazy(() =>
  import("@/features/mascot/components/MascotCanvas").then((m) => ({
    default: m.MascotCanvas,
  })),
);

interface WakingGaiaProps {
  look: MascotLook;
  /** What it does awake; keep its identity between renders. */
  activity: HandsFullActivity;
  /** The ball's width in pixels. */
  size: number;
  /** What a click on it says to a screen reader. */
  label: string;
  /** Hears each click, which also makes it bounce. */
  onPoke: () => void;
  /** Its picture, for as long as it is asleep. */
  still: ReactNode;
}

/** One of a crowd of small GAIAs: a picture until it is pointed at, and the only one awake then. */
export function WakingGaia({
  look,
  activity,
  size,
  label,
  onPoke,
  still,
}: Readonly<WakingGaiaProps>) {
  const ballRef = useRef<HTMLDivElement>(null);
  const [isAwake, wake] = useOnlyOneAwake();
  const [isShown, setIsShown] = useState(false);
  const box = useMemo(() => figureBox(size), [size]);

  const poke = () => {
    onPoke();
    bounce(ballRef.current);
  };
  const wakeUp = () => {
    setIsShown(false);
    wake();
  };

  const button = (
    <Press
      aria-label={label}
      className="absolute inset-0 cursor-pointer rounded-full outline-accent"
      // A finger's tap must land on this same button, so it only wakes afterwards.
      onPointerEnter={(event) => {
        if (event.pointerType === "mouse" && !isAwake) wakeUp();
      }}
      onPress={() => {
        poke();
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
      {!(isAwake && isShown) && still}
      {/* Until its living self has arrived to be clicked, this button still is. */}
      <Suspense fallback={button}>
        {isAwake ? (
          <MascotCanvas
            look={look}
            activity={activity}
            pokeLabel={label}
            onPoke={poke}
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

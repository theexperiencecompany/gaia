"use client";

import type { MascotLook } from "@shared/mascot/options";
import type { MascotActivity } from "@shared/mascot/state";
import { type RefObject, useEffect, useRef, useState } from "react";
import { Press } from "@/components/card-kit/press";
import { useMascotPlayer } from "@/features/mascot/hooks/useMascotPlayer";
import { type BallPlace, useThrow } from "@/features/mascot/hooks/useThrow";
import { cn } from "@/lib/utils";

/** As long as the fade in below. */
const FADE_MS = 200;
/** Every so many clicks it is delighted: hearts one time, confetti the next. The mood outranks the face the click itself pulls. */
const CLICKS_PER_TREAT = 4;
const TREATS: readonly MascotActivity[] = [
  { state: "love", mood: "hearts" },
  { state: "celebrating", mood: "stars" },
];
const TREAT_MS = 2600;

interface MascotCanvasProps {
  look: MascotLook;
  activity: MascotActivity;
  /** What a click on it says to a screen reader; without one it is a picture. */
  pokeLabel?: string;
  onPoke?: () => void;
  /** The box the canvas hangs around the ball. */
  box: { left: number; top: number; width: number; height: number };
  /** It has faded in over its still, which can go. */
  onShown: () => void;
  /** The ball itself, which is what moves when it is thrown. */
  ballRef: RefObject<HTMLDivElement | null>;
  /** The ball's width in pixels. */
  size: number;
  canThrow: boolean;
  onMove?: (place: BallPlace) => void;
}

/** GAIA alive: it moves, follows the pointer, answers a click and likes being stroked. */
export function MascotCanvas({
  look,
  activity,
  pokeLabel,
  onPoke,
  box,
  onShown,
  ballRef,
  size,
  canThrow,
  onMove,
}: MascotCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const clicksRef = useRef(0);
  const [treat, setTreat] = useState<MascotActivity | null>(null);
  const { isReady, player } = useMascotPlayer(
    canvasRef,
    look,
    treat ?? activity,
  );
  useEffect(() => {
    if (!treat) return;
    const over = setTimeout(() => setTreat(null), TREAT_MS);
    return () => clearTimeout(over);
  }, [treat]);
  const poke = () => {
    clicksRef.current += 1;
    // Only when it is free: never in the middle of work, or with its hands full.
    const isFree =
      activity.state === "idle" && !activity.app && !activity.paper;
    if (isFree && clicksRef.current % CLICKS_PER_TREAT === 0)
      setTreat(
        TREATS[(clicksRef.current / CLICKS_PER_TREAT - 1) % TREATS.length],
      );
    onPoke?.();
  };
  const onShownRef = useRef(onShown);
  useEffect(() => {
    onShownRef.current = onShown;
  });
  useEffect(() => {
    if (!isReady) return;
    const faded = setTimeout(() => onShownRef.current(), FADE_MS);
    return () => clearTimeout(faded);
  }, [isReady]);
  useThrow(ballRef, player, size, canThrow, onMove);

  return (
    <>
      <canvas
        ref={canvasRef}
        aria-hidden
        className={cn(
          "pointer-events-none absolute max-w-none transition-opacity duration-200 ease-out",
          !isReady && "opacity-0",
        )}
        style={{
          left: box.left,
          top: box.top,
          width: box.width,
          height: box.height,
        }}
      />
      {pokeLabel && (
        <Press
          aria-label={pokeLabel}
          className={cn(
            "absolute inset-0 rounded-full outline-accent",
            canThrow ? "cursor-grab active:cursor-grabbing" : "cursor-pointer",
          )}
          // A throw captures the pointer, so letting go of one is no click here.
          onPress={poke}
          onPointerDown={(event) => {
            // The right button opens the menu around it.
            if (event.button === 0) player?.touch("mousedown", event);
          }}
          onPointerMove={(event) => player?.touch("mousemove", event)}
          onPointerUp={(event) => player?.touch("mouseup", event)}
          onPointerLeave={(event) => {
            player?.touch("mouseup", event);
            player?.touch("mouseout", event);
          }}
          onKeyDown={(event) => {
            if (event.key !== "Enter" && event.key !== " ") return;
            const ball = event.currentTarget.getBoundingClientRect();
            const middle = {
              clientX: ball.left + ball.width / 2,
              clientY: ball.top + ball.height / 2,
            };
            player?.touch("mousedown", middle);
            player?.touch("mouseup", middle);
          }}
        />
      )}
    </>
  );
}

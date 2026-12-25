"use client";

import type { figureBox } from "@shared/mascot/figure";
import type { MascotLook } from "@shared/mascot/options";
import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import { type RefObject, useEffect, useRef } from "react";
import { Press } from "@/components/card-kit/press";
import { useLivingMascot } from "@/features/mascot/hooks/useLivingMascot";
import { type BallPlace, useThrow } from "@/features/mascot/hooks/useThrow";
import { cn } from "@/lib/utils";

/** As long as the fade in below. */
const FADE_MS = 200;

interface MascotCanvasProps {
  look: MascotLook;
  /** What it does; keep its identity between renders. */
  activity: HandsFullActivity;
  /** What a click on it says to a screen reader; without one it is a picture. */
  pokeLabel?: string | undefined;
  /** Hears a click on it, though not the end of a throw. */
  onPoke?: (() => void) | undefined;
  /** The box the canvas hangs around the ball. */
  box: ReturnType<typeof figureBox>;
  /** It has faded in over its still, which can go. */
  onShown: () => void;
  /** The ball itself. */
  ballRef: RefObject<HTMLElement | null>;
  /** The ball's width in pixels. */
  size: number;
  /** It can be picked up and thrown across the page; it rolls back by itself. */
  canThrow?: boolean;
  /** Where it is while it is carried or flying. */
  onMove?: ((place: BallPlace) => void) | undefined;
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
  canThrow = false,
  onMove,
}: Readonly<MascotCanvasProps>) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const { isReady, mascot } = useLivingMascot(
    canvasRef,
    ballRef,
    look,
    activity,
  );
  useThrow(ballRef, mascot, size, canThrow, onMove);

  // It measures the canvas once, when it wakes.
  useEffect(() => {
    if (box.width > 0) mascot?.resize();
  }, [mascot, box.width]);

  const onShownRef = useRef(onShown);
  useEffect(() => {
    onShownRef.current = onShown;
  });
  useEffect(() => {
    if (!isReady) return;
    const faded = setTimeout(() => onShownRef.current(), FADE_MS);
    return () => clearTimeout(faded);
  }, [isReady]);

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
            "absolute inset-0 rounded-full",
            canThrow && "cursor-grab active:cursor-grabbing",
          )}
          onPointerDown={(event) => mascot?.touch("mousedown", event)}
          onPointerMove={(event) => mascot?.touch("mousemove", event)}
          onPointerUp={(event) => mascot?.touch("mouseup", event)}
          onPointerLeave={(event) => {
            mascot?.touch("mouseup", event);
            mascot?.touch("mouseout", event);
          }}
          onPress={({ detail, currentTarget }) => {
            onPoke?.();
            // A pointer has already pressed it; only the keyboard clicks without one.
            if (detail > 0) return;
            const ball = currentTarget.getBoundingClientRect();
            const middle = {
              clientX: ball.left + ball.width / 2,
              clientY: ball.top + ball.height / 2,
            };
            mascot?.touch("mousedown", middle);
            mascot?.touch("mouseup", middle);
          }}
        />
      )}
    </>
  );
}

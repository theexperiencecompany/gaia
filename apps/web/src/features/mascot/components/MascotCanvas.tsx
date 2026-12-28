"use client";

import type { Gaze } from "@shared/mascot/act.types";
import type { figureBox } from "@shared/mascot/figure";
import type { MascotLook } from "@shared/mascot/options";
import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import { type RefObject, useEffect, useRef, useState } from "react";
import { Press } from "@/components/card-kit/press";
import { useLivingMascot } from "@/features/mascot/hooks/useLivingMascot";
import { type BallPlace, useThrow } from "@/features/mascot/hooks/useThrow";
import { cn } from "@/lib/utils";

/** As long as the fade in below. */
const FADE_MS = 200;
/** By now an act has brought out what it holds. */
const SETTLE_MS = 1100;

interface MascotCanvasProps {
  look: MascotLook;
  /** What it does; keep its identity between renders. */
  activity: HandsFullActivity;
  /** Where it looks; left out, it follows the pointer. */
  gaze?: Gaze | undefined;
  /** Hears every face it puts on. */
  onFeeling?: ((mood: string) => void) | undefined;
  /** What a click on it says to a screen reader; without one it is a picture. */
  pokeLabel?: string | undefined;
  /** Hears a click on it, though not the end of a throw. */
  onPoke?: (() => void) | undefined;
  /** The box the canvas hangs around the ball. */
  box: ReturnType<typeof figureBox>;
  /** It has faded in over its still, which can go. */
  onShown: () => void;
  /** Shown only once its act has begun, for one that takes the place of a picture of it. */
  settles?: boolean;
  /** The ball itself. */
  ballRef: RefObject<HTMLElement | null>;
  /** The ball's width in pixels. */
  size: number;
  /** It can be picked up and thrown across the page; it rolls back by itself. */
  canThrow?: boolean;
  /** Where it is while it is carried or flying. */
  onMove?: ((place: BallPlace) => void) | undefined;
  /** Incremented when the portal host moves to a new DOM parent so observers/canvas refresh. */
  reattachKey?: number | undefined;
}

/** GAIA alive: it moves, follows the pointer, answers a click and likes being stroked. */
export function MascotCanvas({
  look,
  activity,
  gaze,
  onFeeling,
  pokeLabel,
  onPoke,
  box,
  onShown,
  settles = false,
  ballRef,
  size,
  canThrow = false,
  onMove,
  reattachKey,
}: Readonly<MascotCanvasProps>) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const { isReady, mascot } = useLivingMascot(
    canvasRef,
    ballRef,
    look,
    activity,
    gaze,
    onFeeling,
    reattachKey,
  );
  useThrow(ballRef, mascot, size, canThrow, onMove);

  // It measures the canvas once, when it wakes; one that is moved can be off the page just then.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!mascot || !canvas) return;
    let frame = 0;
    const measure = () => {
      cancelAnimationFrame(frame);
      if (canvas.clientWidth === 0) return;
      // Scaled on its way somewhere, it would be measured at that scale: wait until it is there.
      const shown = canvas.getBoundingClientRect().width;
      if (Math.abs(shown - canvas.clientWidth) > 0.5)
        frame = requestAnimationFrame(measure);
      else mascot.resize();
    };
    const observer = new ResizeObserver(measure);
    observer.observe(canvas);
    if (reattachKey) frame = requestAnimationFrame(measure);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [mascot, reattachKey]);

  const onShownRef = useRef(onShown);
  useEffect(() => {
    onShownRef.current = onShown;
  });
  const [isSettled, setIsSettled] = useState(false);
  useEffect(() => {
    if (!isReady) return;
    const wait = settles ? SETTLE_MS : 0;
    const settled = setTimeout(() => setIsSettled(true), wait);
    const faded = setTimeout(() => onShownRef.current(), wait + FADE_MS);
    return () => {
      clearTimeout(settled);
      clearTimeout(faded);
    };
  }, [isReady, settles]);
  const isShown = isReady && (isSettled || !settles);

  return (
    <>
      <canvas
        ref={canvasRef}
        aria-hidden
        className={cn(
          "pointer-events-none absolute max-w-none transition-opacity duration-200 ease-out",
          !isShown && "opacity-0",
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

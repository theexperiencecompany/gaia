"use client";

import { type RefObject, useRef } from "react";
import type { MascotLook } from "@/features/mascot/config/mascot";
import { useMascotPlayer } from "@/features/mascot/hooks/useMascotPlayer";
import type { MascotActivity } from "@/features/mascot/utils/mascotState";
import { cn } from "@/lib/utils";

interface MascotCanvasProps {
  look: MascotLook;
  activity: MascotActivity;
  /** What a click on it says to a screen reader; without one it is a picture. */
  pokeLabel?: string;
  /** The box the canvas hangs around the ball. */
  box: React.CSSProperties;
  onReady: () => void;
}

/** Pass a press on to the canvas, whose own box reaches over what is next to the ball. */
function press(
  canvasRef: RefObject<HTMLCanvasElement | null>,
  type: "mousedown" | "mouseup",
  at: { clientX: number; clientY: number },
) {
  const { clientX, clientY } = at;
  canvasRef.current?.dispatchEvent(new MouseEvent(type, { clientX, clientY }));
}

/** GAIA alive: it moves, follows the pointer and answers a click. */
export function MascotCanvas({
  look,
  activity,
  pokeLabel,
  box,
  onReady,
}: MascotCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const isReady = useMascotPlayer(canvasRef, look, activity, onReady);

  return (
    <>
      <canvas
        ref={canvasRef}
        aria-hidden
        className={cn(
          "pointer-events-none absolute max-w-none",
          !isReady && "opacity-0",
        )}
        style={box}
      />
      {pokeLabel && (
        <button
          type="button"
          aria-label={pokeLabel}
          className="absolute inset-0 cursor-pointer rounded-full outline-accent"
          onPointerDown={(event) => {
            // The right button opens the menu around it.
            if (event.button === 0) press(canvasRef, "mousedown", event);
          }}
          onPointerUp={(event) => press(canvasRef, "mouseup", event)}
          onPointerLeave={(event) => press(canvasRef, "mouseup", event)}
          onKeyDown={(event) => {
            if (event.key !== "Enter" && event.key !== " ") return;
            const ball = event.currentTarget.getBoundingClientRect();
            const middle = {
              clientX: ball.left + ball.width / 2,
              clientY: ball.top + ball.height / 2,
            };
            press(canvasRef, "mousedown", middle);
            press(canvasRef, "mouseup", middle);
          }}
        />
      )}
    </>
  );
}

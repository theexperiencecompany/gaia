"use client";

import { useEffect, useRef } from "react";
import { drawLight } from "@/features/chat/voice/drawLight";
import { useTheme } from "@/lib/theme/theme";
import { useCall } from "@/stores/voiceModeStore";

/** The light in the bottom of the message box, as loud as whoever is talking. */
export function CallLight() {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const { phase, isMuted } = useCall();
  const isDay = useTheme() === "light";
  const latest = useRef({ phase, isMuted, isDay });
  useEffect(() => {
    latest.current = { phase, isMuted, isDay };
  });
  useEffect(() => {
    const canvas = canvasRef.current;
    const gl = canvas?.getContext("webgl2", { antialias: false });
    return canvas && gl
      ? drawLight(canvas, gl, () => latest.current)
      : undefined;
  }, []);
  return (
    <canvas
      ref={canvasRef}
      aria-hidden
      // Its own height: it is not made anew while the message box grows.
      className="pointer-events-none absolute inset-x-0 bottom-0 h-56 w-full fill-accent"
    />
  );
}

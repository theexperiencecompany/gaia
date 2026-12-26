"use client";

import { useId, useRef, useState } from "react";
import { PICTURE } from "@/features/not-found/config/stage";
import { useDrawnLine } from "@/features/not-found/hooks/useDrawnLine";
import { FLIGHT_MS, useMoth } from "@/features/not-found/hooks/useMoth";
import { Board } from "./Board";
import { StandingProp } from "./HeldProp";
import { StageMascot } from "./StageMascot";

/** Out of the box, over GAIA's head, once round and away. */
const FLIGHT =
  "M720 440C720 330 770 256 800 246 876 226 892 212 880 168 870 132 820 134 826 166 834 208 940 182 1008 134";

/** An empty box: a moth flies out of it, and keeps away from the pointer. */
export function BoxScene({ scale }: Readonly<{ scale: number }>) {
  const [flight, setFlight] = useState(1);
  const pathRef = useRef<SVGPathElement>(null);
  const drawnRef = useRef<SVGPathElement>(null);
  const mothRef = useRef<HTMLImageElement>(null);
  const maskId = useId();
  useDrawnLine(drawnRef, flight, FLIGHT_MS);
  const { hasLeft } = useMoth(mothRef, pathRef, flight);

  return (
    <>
      <Board scale={scale}>
        <mask id={maskId} maskUnits="userSpaceOnUse" width="1440" height="900">
          <path
            ref={drawnRef}
            d={FLIGHT}
            pathLength={1}
            strokeDasharray={1}
            fill="none"
            stroke="#fff"
            strokeWidth={10}
          />
        </mask>
        <path
          ref={pathRef}
          d={FLIGHT}
          mask={`url(#${maskId})`}
          fill="none"
          strokeWidth={2.2}
          strokeLinecap="round"
          strokeDasharray=".1 9"
          className={`stroke-(--trail) transition-opacity duration-700 ${hasLeft ? "opacity-0" : ""}`}
        />
      </Board>
      <StageMascot
        scale={scale}
        activity={{ state: "idle", mood: "curious" }}
      />
      {/* biome-ignore lint/performance/noImgElement: moved every frame, already its final size */}
      <img
        ref={mothRef}
        src={PICTURE.moth}
        alt=""
        draggable={false}
        className="pointer-events-none absolute top-0 left-0 z-30 opacity-0"
        style={{ width: 97 * scale }}
      />
      <StandingProp
        scale={scale}
        src={PICTURE.box}
        width={340}
        height={190}
        y={155}
        label="Look in the box again"
        onPress={() => setFlight((n) => n + 1)}
      />
    </>
  );
}

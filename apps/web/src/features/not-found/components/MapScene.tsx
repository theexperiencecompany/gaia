"use client";

import { useId, useRef, useState } from "react";
import { PICTURE } from "@/features/not-found/config/stage";
import { useDrawnLine } from "@/features/not-found/hooks/useDrawnLine";
import { contour } from "@/features/not-found/utils/contour";
import { Board } from "./Board";
import { HeldArea } from "./HeldProp";
import { StageMascot } from "./StageMascot";

/** Each time the map is turned over, GAIA is sure of another way. */
const ROUTES = [
  {
    line: "M-10 676C90 646 130 602 230 602S400 636 500 596 600 476 640 336 760 132 880 144 950 286 940 396 1010 602 1120 596 1262 476 1262 376 1262 306 1310 272",
    end: { x: 1310, y: 272 },
  },
  {
    line: "M1450 676C1340 646 1300 610 1200 606S1010 640 930 590 850 470 800 330 700 130 570 146 500 300 508 400 420 596 310 590 180 480 176 380 180 290 128 250",
    end: { x: 128, y: 250 },
  },
] as const;

const HILL = Array.from({ length: 24 }, (_, i) =>
  contour(1180, 186, 60 + i * 74, 0.4 + i * 0.09),
);

/** GAIA with a map it cannot read. */
export function MapScene({ scale }: Readonly<{ scale: number }>) {
  const [turns, setTurns] = useState(0);
  const drawnRef = useRef<SVGPathElement>(null);
  const maskId = useId();
  useDrawnLine(drawnRef, turns, 3200);
  const route = ROUTES[turns % ROUTES.length];

  return (
    <>
      <Board
        scale={scale}
        under={HILL.map((d) => (
          <path
            key={d}
            d={d}
            fill="none"
            strokeWidth={1.4}
            className="stroke-(--trail)"
          />
        ))}
      >
        <mask
          id={maskId}
          maskUnits="userSpaceOnUse"
          x="-40"
          width="1520"
          height="900"
        >
          <path
            ref={drawnRef}
            d={route.line}
            pathLength={1}
            strokeDasharray={1}
            fill="none"
            stroke="#fff"
            strokeWidth={20}
            strokeLinecap="round"
          />
        </mask>
        <g mask={`url(#${maskId})`}>
          <path
            d={route.line}
            fill="none"
            stroke="#e2574c"
            strokeWidth={3.2}
            strokeLinecap="round"
            strokeDasharray="11 11"
          />
          <circle cx={route.end.x} cy={route.end.y} r={7} fill="#e2574c" />
        </g>
      </Board>
      <StageMascot
        scale={scale}
        activity={{
          state: "idle",
          paper: {
            src: PICTURE.map,
            size: 380,
            mood: turns % 2 ? "confused" : "pondering",
            turns,
          },
        }}
      >
        <HeldArea
          scale={scale}
          src={PICTURE.map}
          width={336}
          height={160}
          y={150}
          label="Turn the map around"
          onPress={() => setTurns((n) => n + 1)}
        />
      </StageMascot>
    </>
  );
}

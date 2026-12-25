import type { ReactNode } from "react";
import { BALL, BOARD } from "@/features/not-found/config/stage";

const FOUR_X = [368, 1072];

interface BoardProps {
  scale: number;
  /** Off when the page draws its own 4s. */
  hasFours?: boolean;
  /** What lies under the 4s, and over them. */
  under?: ReactNode;
  children?: ReactNode;
}

/** The quiet drawing behind GAIA, who is the 0 between the 4s. */
export function Board({
  scale,
  hasFours = true,
  under,
  children,
}: Readonly<BoardProps>) {
  return (
    <svg
      aria-hidden="true"
      viewBox={`0 0 ${BOARD.width} ${BOARD.height}`}
      className="pointer-events-none absolute top-1/2 left-1/2 max-w-none -translate-1/2 overflow-visible"
      style={{ width: BOARD.width * scale, height: BOARD.height * scale }}
    >
      {under}
      {hasFours &&
        FOUR_X.map((x) => (
          <text
            key={x}
            x={x}
            y={BALL.y + 154}
            textAnchor="middle"
            className="fill-(--ink) font-serif text-[440px] font-bold"
          >
            4
          </text>
        ))}
      {children}
    </svg>
  );
}

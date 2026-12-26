import type { ReactNode } from "react";
import { easeOut } from "@/features/landing/components/phone/motion";

interface ArrivingProps {
  enterFrames: number;
  from: "me" | "them";
  /** The share of the row it may fill. */
  maxWidth: string;
  children: ReactNode;
}

/** A row that inflates from its tail's corner as it arrives. */
export function Arriving({
  enterFrames,
  from,
  maxWidth,
  children,
}: Readonly<ArrivingProps>) {
  const share = easeOut(enterFrames, 14);
  return (
    <div
      style={{
        display: "flex",
        width: "100%",
        justifyContent: from === "me" ? "flex-end" : "flex-start",
      }}
    >
      <div
        style={{
          maxWidth,
          transform: `scale(${0.5 + 0.5 * share})`,
          transformOrigin: from === "me" ? "bottom right" : "bottom left",
          opacity: Math.min(1, share * 2.2),
        }}
      >
        {children}
      </div>
    </div>
  );
}

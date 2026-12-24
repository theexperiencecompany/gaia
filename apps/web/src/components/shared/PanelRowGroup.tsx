import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";

/** The surface a run of PanelRows sits on, so related rows read as one group. */
export function PanelRowGroup({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <div
      className={surfaceVariants({
        pad: "none",
        className: "flex flex-col p-1",
      })}
    >
      {children}
    </div>
  );
}

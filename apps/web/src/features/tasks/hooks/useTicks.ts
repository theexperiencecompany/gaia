"use client";

import { useState } from "react";

/** Which of several things an answer is for: all of them, until some are unticked. */
export function useTicks(ids: string[]) {
  const [leftOut, setLeftOut] = useState<ReadonlySet<string>>(new Set());
  return {
    ticked: ids.filter((id) => !leftOut.has(id)),
    isTicked: (id: string) => !leftOut.has(id),
    toggle: (id: string) => {
      const next = new Set(leftOut);
      if (!next.delete(id)) next.add(id);
      setLeftOut(next);
    },
  };
}

export type Ticks = ReturnType<typeof useTicks>;

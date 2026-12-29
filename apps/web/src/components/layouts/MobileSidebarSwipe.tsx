"use client";

import { useDrag } from "@use-gesture/react";
import type { RefObject } from "react";

interface MobileSidebarSwipeProps {
  target: RefObject<HTMLDivElement | null>;
  onOpen: () => void;
  onClose: () => void;
}

/** Mobile-only horizontal swipe handler; kept out of desktop bundles via next/dynamic. */
export function MobileSidebarSwipe({
  target,
  onOpen,
  onClose,
}: Readonly<MobileSidebarSwipeProps>) {
  // @warning: Removing the `target` option from useDrag will cause HeroUI Buttons to not work properly.
  // For more details, see: https://github.com/hey-gaia/gaia/issues/44
  useDrag(
    ({ movement: [mx, my], last, tap }) => {
      if (tap) return;
      if (last && Math.abs(mx) > Math.abs(my)) {
        if (mx > 0) onOpen();
        else if (mx < 0) onClose();
      }
    },
    {
      filterTaps: true,
      threshold: 10,
      axis: "x",
      target,
    },
  );

  return null;
}

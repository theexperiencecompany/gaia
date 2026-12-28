"use client";

import { useRef } from "react";
import { cn } from "@/lib/utils";
import { GaiaPicture } from "./GaiaPicture";
import { SLOT_SIZES, useSlot } from "./slots";
import type { SlotAct, SlotName } from "./slots.types";

interface GaiaSlotProps {
  name: SlotName;
  size?: number;
  /** Keep its identity between renders. */
  act?: SlotAct;
  className?: string;
}

/** Room for GAIA. A chat has one living GAIA, which comes here while this is on screen; anywhere else this is a picture of it. */
export function GaiaSlot({
  name,
  size = SLOT_SIZES[name],
  act,
  className,
}: Readonly<GaiaSlotProps>) {
  const ref = useRef<HTMLDivElement>(null);
  const { isInChat, isElsewhere } = useSlot(ref, name, size, act);
  return (
    <div
      ref={ref}
      data-testid={`gaia-slot-${name}`}
      className={cn("relative shrink-0", className)}
      style={{ width: size, height: size }}
    >
      {(!isInChat || isElsewhere) && <GaiaPicture size={size} />}
    </div>
  );
}

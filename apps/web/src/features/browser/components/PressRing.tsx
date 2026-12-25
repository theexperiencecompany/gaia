"use client";

import * as m from "motion/react-m";
import { LIVE_CLICK_RING_MS } from "../constants";
import type { LivePress } from "../types";

/** A ring at the spot of a press on the live screen, GAIA's or the user's own finger. */
export function PressRing({ press }: Readonly<{ press: LivePress | null }>) {
  if (!press) return null;
  return (
    <span
      data-testid="live-press"
      aria-hidden="true"
      className="pointer-events-none absolute z-10"
      style={{ left: `${press.x * 100}%`, top: `${press.y * 100}%` }}
    >
      <m.span
        key={press.clicks}
        className="absolute -top-3 -left-3 size-6 rounded-full bg-accent-soft ring-2 ring-accent"
        initial={{ scale: 0.4, opacity: 1 }}
        animate={{ scale: 1.6, opacity: 0 }}
        transition={{ duration: LIVE_CLICK_RING_MS / 1000, ease: "easeOut" }}
      />
    </span>
  );
}

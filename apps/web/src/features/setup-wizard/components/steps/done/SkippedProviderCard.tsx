"use client";

import { Alert01Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import * as m from "motion/react-m";
import { CARD_TRANSITION, CARD_VARIANTS } from "./doneMotion";

/** Why chat cannot start yet; the Done actions below carry the way to fix it. */
export function SkippedProviderCard() {
  return (
    <m.div
      variants={CARD_VARIANTS}
      transition={CARD_TRANSITION}
      className={surfaceVariants({ size: "lg", className: "w-full" })}
    >
      <div className="flex gap-3">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-warning-soft">
          <Alert01Icon size={18} className="text-warning" />
        </span>
        <div className="min-w-0">
          <p className="text-sm font-semibold text-ink">
            You skipped provider setup
          </p>
          <p className="mt-1 text-sm leading-relaxed text-ink-muted">
            Chat requires a provider to work. Add a key in{" "}
            <span className="font-medium text-ink-body">
              Settings, under Providers &amp; Tools
            </span>{" "}
            to start chatting — one key is all it takes.
          </p>
        </div>
      </div>
    </m.div>
  );
}

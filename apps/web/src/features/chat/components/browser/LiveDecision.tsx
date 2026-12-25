"use client";

import { Spinner } from "@heroui/react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import type { BrowserHandoffDecision } from "@/types/features/browserTaskTypes";

/**
 * The user's answer to the step they were handed: I'm done, or stop the task. The chat
 * card's buttons, without the card kit, whose weight a phone would wait on to open the link.
 */
export function LiveDecision({
  decide,
  decided,
}: Readonly<{
  decide: (decision: BrowserHandoffDecision) => void;
  decided: BrowserHandoffDecision | null;
}>) {
  if (decided) {
    return (
      <div className="flex h-9 items-center gap-2 text-sm text-ink-body">
        <Spinner size="sm" color="current" />
        {decided === "continue" ? "Continuing…" : "Stopping…"}
      </div>
    );
  }
  return (
    <div className="flex items-center gap-2">
      <GaiaButton
        variant="primary"
        className="flex-1 font-semibold"
        onPress={() => decide("continue")}
      >
        I&rsquo;m done
      </GaiaButton>
      <GaiaButton
        variant="ghost"
        tone="faint"
        className="shrink-0"
        onPress={() => decide("cancel")}
      >
        Stop task
      </GaiaButton>
    </div>
  );
}

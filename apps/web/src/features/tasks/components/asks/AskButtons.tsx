"use client";

import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import type { AskFoot } from "@/features/tasks/model/askWays.types";

/** The ways to answer an ask, in a row at the foot of its card. */
export function AskButtons({
  ask: { main, other, onLater, isBusy },
  children,
}: {
  ask: AskFoot;
  /** What stands at the end of the row. */
  children?: ReactNode;
}) {
  if (!main && !other && !onLater && !children) return null;
  return (
    <div className="flex flex-wrap items-center gap-2">
      {main && (
        <GaiaButton
          size="sm"
          className="text-sm"
          variant="primary"
          isPending={isBusy}
          isDisabled={main.isDisabled}
          onPress={main.onPress}
        >
          {main.label}
        </GaiaButton>
      )}
      {other && (
        <GaiaButton
          size="sm"
          className="text-sm"
          variant="default-soft"
          isDisabled={isBusy}
          onPress={other.onPress}
        >
          {other.label}
        </GaiaButton>
      )}
      {onLater && (
        <GaiaButton
          size="sm"
          className="text-sm"
          variant="raised-ghost"
          isDisabled={isBusy}
          onPress={onLater}
        >
          Remind me tomorrow
        </GaiaButton>
      )}
      {children}
    </div>
  );
}

"use client";

import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LaterMenu } from "@/features/tasks/components/asks/LaterMenu";
import type { AskFoot } from "@/features/tasks/model/askWays.types";

/** The ways to answer an ask, in a row at the foot of its card. */
export function AskButtons({
  ask: { main, other, later, isBusy },
  children,
}: {
  ask: AskFoot;
  /** What stands at the end of the row. */
  children?: ReactNode;
}) {
  if (!main && !other && !later && !children) return null;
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
      {later && (
        <LaterMenu
          later={later}
          size="sm"
          className="text-sm"
          isDisabled={isBusy}
        />
      )}
      {children}
    </div>
  );
}

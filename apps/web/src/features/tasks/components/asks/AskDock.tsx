"use client";

import { Kbd } from "@heroui/react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LaterMenu } from "@/features/tasks/components/asks/LaterMenu";
import { Dock } from "@/features/tasks/components/page/Dock";
import type { AskFoot } from "@/features/tasks/model/askWays.types";
import { usePlatform } from "@/hooks/ui/usePlatform";

/** The answers to an ask, at the foot of its page, between the way to the one before and the one after. */
export function AskDock({
  ask: { main, other, later, isBusy },
  onBack,
  onNext,
}: {
  ask: AskFoot;
  onBack?: () => void;
  onNext?: () => void;
}) {
  const { modifierKeyName } = usePlatform();
  const hasAnswers = main || other || later;
  return (
    <Dock onBack={onBack} onNext={onNext}>
      {hasAnswers && (
        <>
          {main && (
            <GaiaButton
              variant="primary"
              isPending={isBusy}
              isDisabled={main.isDisabled}
              onPress={main.onPress}
              className="h-10 min-w-0"
            >
              <span title={main.label} className="max-w-64 truncate">
                {main.label}
              </span>
              <Kbd className="@max-md:hidden">
                <Kbd.Abbr keyValue={modifierKeyName} />
                <Kbd.Abbr keyValue="enter" />
              </Kbd>
            </GaiaButton>
          )}
          {other && (
            <GaiaButton
              variant="default-soft"
              isDisabled={isBusy}
              onPress={other.onPress}
              className="h-10"
            >
              {other.label}
            </GaiaButton>
          )}
          {later && (
            <LaterMenu later={later} isDisabled={isBusy} className="h-10" />
          )}
        </>
      )}
    </Dock>
  );
}

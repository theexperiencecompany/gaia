"use client";

import { Kbd } from "@heroui/react";
import { Clock01Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { Dock } from "@/features/tasks/components/page/Dock";
import type { AskButton } from "@/features/tasks/model/askButtons";
import { usePlatform } from "@/hooks/ui/usePlatform";

/** The answers to an ask, at the foot of its page, between the way to the one before and the one after. */
export function AskDock({
  main,
  isBusy,
  deny,
  onTomorrow,
  onBack,
  onNext,
}: {
  /** Unset when it is answered in words. */
  main?: AskButton;
  isBusy: boolean;
  deny?: AskButton;
  onTomorrow?: () => void;
  onBack?: () => void;
  onNext?: () => void;
}) {
  const { modifierKeyName } = usePlatform();
  const hasAnswers = main || deny || onTomorrow;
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
          {deny && (
            <GaiaButton
              variant="default-soft"
              isDisabled={isBusy}
              onPress={deny.onPress}
              className="h-10"
            >
              {deny.label}
            </GaiaButton>
          )}
          {onTomorrow && (
            <GaiaButton
              variant="raised-ghost"
              isDisabled={isBusy}
              onPress={onTomorrow}
              className="h-10"
            >
              <Clock01Icon className="size-4.5 @max-md:hidden" />
              <span className="@max-md:hidden">Remind me tomorrow</span>
              <span className="@md:hidden">Tomorrow</span>
            </GaiaButton>
          )}
        </>
      )}
    </Dock>
  );
}

"use client";

import { Kbd } from "@heroui/react";
import {
  ArrowLeft02Icon,
  ArrowRight02Icon,
  Clock01Icon,
  PencilEdit02Icon,
} from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { StepButton } from "@/features/tasks/components/asks/StepButton";
import type { AskButton } from "@/features/tasks/model/askButtons";
import { usePlatform } from "@/hooks/ui/usePlatform";

/** The answers to an ask, at the foot of its page, between the way to the one before and the one after. */
export function AskDock({
  main,
  isBusy,
  deny,
  onEdit,
  isEditing,
  onTomorrow,
  onBack,
  onNext,
}: {
  /** Unset when it is answered in words or by picking. */
  main?: AskButton;
  isBusy: boolean;
  deny?: AskButton;
  onEdit?: () => void;
  isEditing: boolean;
  onTomorrow?: () => void;
  onBack?: () => void;
  onNext?: () => void;
}) {
  const { modifierKeyName } = usePlatform();
  const hasAnswers = main || deny || onEdit || onTomorrow;
  return (
    <div className="flex items-center justify-center gap-3">
      <StepButton label="Previous" onStep={onBack} className="@max-md:hidden">
        <ArrowLeft02Icon className="size-5" />
      </StepButton>
      {hasAnswers && (
        <div className="flex h-13 min-w-0 items-center gap-1.5 rounded-full bg-card p-1.5">
          {main && (
            <GaiaButton
              shape="pill"
              variant="primary"
              isPending={isBusy}
              onPress={main.onPress}
              className="h-10 min-w-0"
            >
              <span className="truncate">{main.label}</span>
              <Kbd className="@max-md:hidden">
                <Kbd.Abbr keyValue={modifierKeyName} />
                <Kbd.Abbr keyValue="enter" />
              </Kbd>
            </GaiaButton>
          )}
          {deny && (
            <GaiaButton
              shape="pill"
              variant="default-solid"
              isDisabled={isBusy}
              onPress={deny.onPress}
              className="h-10"
            >
              {deny.label}
            </GaiaButton>
          )}
          {onEdit && (
            <GaiaButton
              shape="pill"
              variant="default-solid"
              onPress={onEdit}
              className="h-10"
            >
              <PencilEdit02Icon className="size-4.5 @max-md:hidden" />
              {isEditing ? "Keep GAIA's words" : "Edit"}
            </GaiaButton>
          )}
          {onTomorrow && (
            <GaiaButton
              shape="pill"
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
        </div>
      )}
      <StepButton label="Next" onStep={onNext} className="@max-md:hidden">
        <ArrowRight02Icon className="size-5" />
      </StepButton>
    </div>
  );
}

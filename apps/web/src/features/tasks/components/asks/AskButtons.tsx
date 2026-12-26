"use client";

import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import type { AskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import {
  type AskEdits,
  canWait,
  denyButton,
  mainButton,
} from "@/features/tasks/model/askButtons";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** The ways to answer an ask, in a row at the foot of its card. */
export function AskButtons({
  task,
  answer,
  edits,
  onFix,
  children,
}: {
  task: AskingTask;
  answer: AskAnswer;
  /** What you changed on it first. */
  edits: AskEdits;
  /** Opens the task's settings, where some things are put right. */
  onFix: () => void;
  /** What stands at the end of the row. */
  children?: ReactNode;
}) {
  const main = mainButton(task, answer, edits, onFix);
  const deny = denyButton(task, answer);
  if (!main && !deny && !canWait(task) && !children) return null;
  return (
    <div className="flex flex-wrap items-center gap-2">
      {main && (
        <GaiaButton
          size="sm"
          className="text-sm"
          variant="primary"
          isPending={answer.isBusy}
          isDisabled={main.isDisabled}
          onPress={main.onPress}
        >
          {main.label}
        </GaiaButton>
      )}
      {deny && (
        <GaiaButton
          size="sm"
          className="text-sm"
          variant="default-soft"
          isDisabled={answer.isBusy}
          onPress={deny.onPress}
        >
          {deny.label}
        </GaiaButton>
      )}
      {canWait(task) && (
        <GaiaButton
          size="sm"
          className="text-sm"
          variant="raised-ghost"
          isDisabled={answer.isBusy}
          onPress={() => void answer.tomorrow()}
        >
          Remind me tomorrow
        </GaiaButton>
      )}
      {children}
    </div>
  );
}

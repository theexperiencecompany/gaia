"use client";

import type { AskButton } from "@shared/api/generated";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useAskEdits } from "@/features/tasks/hooks/useAskEdits";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import { asking, keyOf } from "@/features/tasks/model/askEdits";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { buttonsOf, requestOf } from "@/features/tasks/model/askWays";
import type {
  LaterTime,
  Pressable,
  ShownButton,
} from "@/features/tasks/model/askWays.types";

/** One ask as it stands: what you did on it, and every way to answer it, ready to be drawn. */
export function useAsk(
  task: AskingTask,
  {
    onAnswered,
    onSettings,
    isTooSoon,
  }: {
    onAnswered?: () => void;
    /** Whether it came so lately that a press can only have been meant for the one before it. */
    isTooSoon?: () => boolean;
    /** Opens the task's settings, or in them what starts it, where some things are put right. */
    onSettings?: (part: "settings" | "start") => void;
  } = {},
) {
  const { field, later } = task.ask.ways;
  const { isBusy, answer, rewrite } = useAskAnswer(task, onAnswered);
  const kept = useKeptEdits(keyOf(task));
  const { fields, made } = useAskEdits(task, kept, rewrite);
  const { connectIntegration } = useIntegrations();

  const press = (button: AskButton) => {
    if (isTooSoon?.()) return;
    if (button.opens === "sign_in") {
      if (task.ask.connects) void connectIntegration(task.ask.connects);
      return;
    }
    if (button.opens) {
      onSettings?.(button.opens);
      return;
    }
    const request = requestOf(task, button, made);
    if (request) void answer(request, button);
  };
  const pressable = (shown?: ShownButton): Pressable | undefined =>
    shown && {
      label: shown.label,
      onPress: () => press(shown.button),
      isDisabled: !shown.isReady,
    };
  const { main, other } = buttonsOf(task, made);
  return {
    isBusy,
    /** GAIA is changing a text of it the way you said. */
    isChanging: made.isChanging,
    main: pressable(main),
    other: pressable(other),
    later:
      later.length > 0
        ? {
            times: later,
            onPick: ({ at, said }: LaterTime) =>
              void answer({ answer: "later", at }, { said, is_undoable: true }),
          }
        : undefined,
    /** What the ask's content takes. */
    fields: {
      ...fields,
      /** Tells GAIA in your own words, about some of several things when you say which. */
      onSay: field
        ? (words: string, approvalIds: string[] = []) =>
            asking(
              kept,
              words,
              answer(
                { answer: "say", words, approval_ids: approvalIds },
                field,
              ),
            )
        : undefined,
    },
    asking: kept.edits.asking,
  };
}

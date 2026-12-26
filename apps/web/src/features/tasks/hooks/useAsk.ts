"use client";

import type { AskButton } from "@shared/api/generated";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useAskEdits } from "@/features/tasks/hooks/useAskEdits";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import { useTaskChat } from "@/features/tasks/hooks/useTaskChat";
import { keyOf } from "@/features/tasks/model/askEdits";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { buttonsOf, requestOf } from "@/features/tasks/model/askWays";
import type {
  Pressable,
  ShownButton,
} from "@/features/tasks/model/askWays.types";

const LATER = { said: null, is_undoable: false };

/** One ask as it stands: what you did on it, and every way to answer it, ready to be drawn. */
export function useAsk(
  task: AskingTask,
  {
    onAnswered,
    onSettings,
  }: {
    onAnswered?: () => void;
    /** Opens the task's settings, or in them what starts it, where some things are put right. */
    onSettings?: (part: "settings" | "start") => void;
  } = {},
) {
  const { field, can_wait } = task.ask.ways;
  const { isBusy, answer, rewrite } = useAskAnswer(task, onAnswered);
  const { fields, made } = useAskEdits(
    task,
    useKeptEdits(keyOf(task)),
    rewrite,
  );
  const { connectIntegration } = useIntegrations();
  const openChat = useTaskChat();

  const press = (button: AskButton) => {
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
    onLater: can_wait
      ? () => void answer({ answer: "later" }, LATER)
      : undefined,
    /** What the ask's content takes. */
    fields: {
      ...fields,
      /** Tells GAIA in your own words, about some of several things when you say which. */
      onSay: field
        ? (words: string, approvalIds: string[] = []) =>
            answer({ answer: "say", words, approval_ids: approvalIds }, field)
        : undefined,
    },
    /** Says it in the chat about it, and opens that. */
    talk: async (text: string): Promise<boolean> => {
      try {
        await openChat(task, text);
        return true;
      } catch {
        // The API client has said why; the words stay where they were typed.
        return false;
      }
    },
  };
}

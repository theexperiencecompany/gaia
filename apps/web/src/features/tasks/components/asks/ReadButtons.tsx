"use client";

import { AskButtons } from "@/features/tasks/components/asks/AskButtons";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import { keyOf } from "@/features/tasks/model/askEdits";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** Under a result GAIA told you in the chat, which is the thing to read itself: only that you did. */
export function ReadButtons({ task }: { task: AskingTask }) {
  const answer = useAskAnswer(task, useKeptEdits(keyOf(task)));
  return (
    <AskButtons
      task={task}
      answer={answer}
      edits={{}}
      onFix={() => undefined}
    />
  );
}

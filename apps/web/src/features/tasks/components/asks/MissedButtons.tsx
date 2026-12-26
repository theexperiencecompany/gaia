"use client";

import { AskButtons } from "@/features/tasks/components/asks/AskButtons";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import { keyOf } from "@/features/tasks/model/askEdits";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

const NOTHING_TO_FIX = () => undefined;

/** Beside a question you missed: have it asked again, or let it go, without opening it. */
export function MissedButtons({ task }: { task: AskingTask }) {
  const answer = useAskAnswer(task, useKeptEdits(keyOf(task)));
  return (
    <AskButtons task={task} answer={answer} edits={{}} onFix={NOTHING_TO_FIX} />
  );
}

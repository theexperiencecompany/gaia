"use client";

import { AskButtons } from "@/features/tasks/components/asks/AskButtons";
import { useAsk } from "@/features/tasks/hooks/useAsk";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** Only the ways to answer an ask, where what it says stands beside or above it already. */
export function OnlyButtons({ task }: { task: AskingTask }) {
  return <AskButtons ask={useAsk(task)} />;
}

"use client";

import { useRouter } from "next/navigation";

import { AskCard } from "@/features/tasks/components/asks/AskCard";
import { AskOver } from "@/features/tasks/components/asks/AskOver";
import { OnlyButtons } from "@/features/tasks/components/asks/OnlyButtons";
import { taskPath } from "@/features/tasks/constants";
import type { ChatAsk } from "@/features/tasks/model/chatAsks.types";

/** What GAIA asked in a task's chat: its card while it waits for you, then what you said. */
export function ChatAskCard({ ask }: { ask: ChatAsk }) {
  const router = useRouter();
  const { open, steps, isUnderMessage } = ask;
  // The message above is the result itself.
  if (open && isUnderMessage) return <OnlyButtons task={open} />;
  if (open)
    return (
      <AskCard
        task={open}
        inChat={ask}
        onOpenPage={() => router.push(taskPath(open.id))}
      />
    );
  return steps.length > 0 ? <AskOver steps={steps} /> : null;
}

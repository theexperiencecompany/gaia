"use client";

import { format, parseISO } from "date-fns";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useGiveAnswer } from "@/features/tasks/hooks/useGiveAnswer";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** A reply GAIA sends by itself: when it leaves, what it says, and the way to stop it first. */
export function GoingOut({
  taskId,
  reply,
}: {
  taskId: string;
  reply: NonNullable<Task["goingOut"]>;
}) {
  const { isBusy, give, keep } = useGiveAnswer();
  return (
    <li className="flex items-center gap-3 px-2 text-sm">
      <p title={reply.body} className="min-w-0 flex-1 truncate text-ink-muted">
        <span className="text-ink">
          Sending to {reply.to} at {format(parseISO(reply.at), "h:mm a")}
        </span>{" "}
        {reply.body}
      </p>
      <GaiaButton
        size="sm"
        variant="default-soft"
        isPending={isBusy}
        onPress={() =>
          void give(async () =>
            keep(await tasksApi.answerAsk(taskId, { answer: "undo" })),
          )
        }
      >
        Stop
      </GaiaButton>
    </li>
  );
}

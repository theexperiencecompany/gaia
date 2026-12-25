"use client";

import { QuickReplyRow } from "@/features/tasks/components/asks/QuickReplyRow";
import type { QuickAnswer } from "@/features/tasks/hooks/useQuickAnswer";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** Every short reply under the next, to read down in one go. */
export function QuickReplyList({
  replies,
  answer,
}: {
  replies: AskingTask[];
  answer: QuickAnswer;
}) {
  return (
    <ul className="divide-y divide-line">
      {replies.map((reply) => (
        <QuickReplyRow
          key={reply.id}
          task={reply}
          isTicked={answer.isTicked(reply.id)}
          onToggle={() => answer.toggle(reply.id)}
        />
      ))}
    </ul>
  );
}

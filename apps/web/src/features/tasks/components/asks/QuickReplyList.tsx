"use client";

import { useState } from "react";

import { QuickReplyRow } from "@/features/tasks/components/asks/QuickReplyRow";
import type { QuickAnswer } from "@/features/tasks/hooks/useQuickAnswer";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** Every short reply under the next, to read down in one go; one at a time opens to be changed. */
export function QuickReplyList({
  replies,
  answer,
}: {
  replies: AskingTask[];
  answer: QuickAnswer;
}) {
  const [openId, setOpenId] = useState<string>();
  return (
    <ul className="space-y-2">
      {replies.map((reply) => (
        <QuickReplyRow
          key={reply.id}
          task={reply}
          answer={answer}
          isOpen={reply.id === openId}
          onOpen={() => setOpenId(reply.id === openId ? undefined : reply.id)}
        />
      ))}
    </ul>
  );
}

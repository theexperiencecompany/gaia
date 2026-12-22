"use client";

import { BubbleChatIcon, CheckmarkCircle02Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AskShell } from "./AskShell";
import { MessageField } from "./MessageField";
import { noReplyLine } from "./statusModel";
import type { Task } from "./taskModel";

/** The answers a task's ask can take, each one a real call: the approval ledger or the task's chat. */
export type AskAnswer =
  | { kind: "approve" }
  | { kind: "deny" }
  | { kind: "reply"; text: string };

const LABEL = {
  approval: { text: "Needs your approval", Icon: CheckmarkCircle02Icon },
  question: { text: "GAIA has a question", Icon: BubbleChatIcon },
} as const;

/** The thing GAIA wants to send, as the approval card carries it (args_preview). */
function Draft({ draft }: { draft: NonNullable<Task["ask"]>["draft"] }) {
  if (!draft) return null;
  return (
    <div className="space-y-2 rounded-2xl bg-zinc-900 p-3">
      <dl className="space-y-1 text-xs">
        <div className="flex gap-2">
          <dt className="w-12 shrink-0 text-zinc-500">To</dt>
          <dd className="min-w-0 text-zinc-300">{draft.to}</dd>
        </div>
        <div className="flex gap-2">
          <dt className="w-12 shrink-0 text-zinc-500">Subject</dt>
          <dd dir="auto" className="min-w-0 text-zinc-300">
            {draft.subject}
          </dd>
        </div>
      </dl>
      <p className="whitespace-pre-line text-sm leading-6 text-zinc-200">
        {draft.body}
      </p>
    </div>
  );
}

/**
 * What GAIA is blocked on, answerable in place. An approval shows what will be
 * sent; a question takes a reply and says what happens without one.
 */
export default function TaskAsk({
  task,
  onAnswer,
}: {
  task: Task;
  onAnswer: (answer: AskAnswer) => void;
}) {
  const ask = task.ask;
  if (!ask) return null;
  const { text, Icon } = LABEL[ask.kind];

  return (
    <AskShell label={text} Icon={Icon}>
      <p className="text-sm leading-6 text-zinc-100">{ask.prompt}</p>

      {ask.kind === "approval" && (
        <>
          <Draft draft={ask.draft} />
          <div className="flex gap-2">
            <GaiaButton
              size="sm"
              variant="primary"
              className="font-medium"
              onPress={() => onAnswer({ kind: "approve" })}
            >
              Approve and send
            </GaiaButton>
            <GaiaButton
              size="sm"
              variant="default-soft"
              onPress={() => onAnswer({ kind: "deny" })}
            >
              Don't send
            </GaiaButton>
          </div>
        </>
      )}

      {ask.kind === "question" && (
        <>
          <MessageField
            label="Reply to GAIA"
            onSend={(reply) => onAnswer({ kind: "reply", text: reply })}
          />
          {ask.ifNoReply && (
            <p className="text-xs leading-5 text-zinc-500">
              {noReplyLine(ask.ifNoReply, task.nextCheck)}
            </p>
          )}
        </>
      )}
    </AskShell>
  );
}

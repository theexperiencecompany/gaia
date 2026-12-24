"use client";

import { BubbleChatIcon, CheckmarkCircle02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AskShell } from "@/features/tasks/components/AskShell";
import { MessageField } from "@/features/tasks/components/MessageField";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** The answers a task's ask can take. */
export type AskAnswer =
  | { kind: "approve" }
  | { kind: "deny" }
  | { kind: "reply"; text: string };

const LABEL = {
  approval: { text: "Needs your approval", Icon: CheckmarkCircle02Icon },
  question: { text: "GAIA has a question", Icon: BubbleChatIcon },
} as const;

/** What GAIA is blocked on, answerable in place: an approval shows what will happen, a question takes a reply. */
export default function TaskAsk({
  task,
  onAnswer,
  isAnswering,
}: {
  task: Task;
  onAnswer: (answer: AskAnswer) => void;
  /** The answer is on its way, so it can't be given twice. */
  isAnswering: boolean;
}) {
  const { ask } = task;
  if (ask?.kind !== "approval" && ask?.kind !== "question") return null;
  const { text, Icon } = LABEL[ask.kind];

  return (
    <AskShell label={text} Icon={Icon}>
      <p className="text-sm leading-6 text-ink">{ask.prompt}</p>

      {ask.kind === "approval" && (
        <>
          {ask.preview && (
            <p
              dir="auto"
              className={surfaceVariants({
                tone: "inset",
                size: "sm",
                className:
                  "max-h-80 overflow-y-auto whitespace-pre-line text-sm leading-6 text-ink",
              })}
            >
              {ask.preview}
            </p>
          )}
          <div className="flex gap-2">
            <GaiaButton
              size="sm"
              variant="primary"
              className="font-medium"
              isDisabled={isAnswering}
              onPress={() => onAnswer({ kind: "approve" })}
            >
              Approve
            </GaiaButton>
            <GaiaButton
              size="sm"
              variant="default-soft"
              isDisabled={isAnswering}
              onPress={() => onAnswer({ kind: "deny" })}
            >
              Don't do it
            </GaiaButton>
          </div>
        </>
      )}

      {ask.kind === "question" && (
        <>
          {ask.choices.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {ask.choices.map((choice) => (
                <GaiaButton
                  key={choice}
                  size="sm"
                  variant="default-soft"
                  isDisabled={isAnswering}
                  onPress={() => onAnswer({ kind: "reply", text: choice })}
                >
                  {choice}
                </GaiaButton>
              ))}
            </div>
          )}
          <MessageField
            label="Reply to GAIA"
            onSend={(reply) => onAnswer({ kind: "reply", text: reply })}
          />
        </>
      )}
    </AskShell>
  );
}

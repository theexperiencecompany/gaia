"use client";

import { surfaceVariants } from "@shared/cards/surface";

import { AskButtons } from "@/features/tasks/components/asks/AskButtons";
import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { AskHeading } from "@/features/tasks/components/asks/AskHeading";
import { FullPageButton } from "@/features/tasks/components/asks/FullPageButton";
import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { Story } from "@/features/tasks/components/asks/Story";
import { StoryStep } from "@/features/tasks/components/asks/StoryStep";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useAskEdits } from "@/features/tasks/hooks/useAskEdits";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import { isFixedInSettings } from "@/features/tasks/model/askButtons";
import { keyOf } from "@/features/tasks/model/askEdits";
import { wordsOf } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { inShort, storyOf } from "@/features/tasks/model/askStory";
import type { ChatAsk } from "@/features/tasks/model/chatAsks.types";

/** An ask opened in the list or in its chat: its page a size smaller, with only what began it, and the ways to answer. */
export function AskCard({
  task,
  onOpenPage,
  inChat,
}: {
  task: AskingTask;
  onOpenPage: () => void;
  /** In its own chat no line above says what is asked, and the chat itself is the rest of the story. */
  inChat?: Pick<ChatAsk, "told" | "steps">;
}) {
  const { ask } = task;
  const kept = useKeptEdits(keyOf(task));
  const answer = useAskAnswer(task, kept);
  const edits = useAskEdits(kept, answer.rewrite);
  const { before, now } = storyOf(task, inChat?.told);
  const began = inChat
    ? before.filter(({ by }) => by === "them")
    : inShort(before);

  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        className: "@container space-y-4 text-sm leading-6",
      })}
    >
      {inChat && (
        <p
          dir="auto"
          className="text-base leading-6 font-medium text-pretty text-ink-strong wrap-anywhere"
        >
          <AskHeading words={wordsOf(task)} facts={ask.facts} />
        </p>
      )}
      <Story steps={began} isCompact>
        {inChat?.steps.map((step) => (
          <StoryStep key={step.did} step={step} isFirst={false} isCompact />
        ))}
        <GaiaSays part={now} facts={ask.facts} after={ask.after} isCompact>
          <AskContent
            size="card"
            task={task}
            ticks={answer.ticks}
            found={now.found}
            onReply={answer.reply}
            onAskGaia={inChat ? undefined : answer.talk}
            onInstead={answer.instead}
            onElsewhere={answer.watchElsewhere}
            onResend={answer.resend}
            {...edits.fields}
          />
        </GaiaSays>
      </Story>
      <AskButtons
        task={task}
        answer={answer}
        edits={edits.made}
        onFix={onOpenPage}
      >
        {!inChat && !isFixedInSettings(task) && (
          <FullPageButton onPress={onOpenPage} />
        )}
      </AskButtons>
    </div>
  );
}

"use client";

import { surfaceVariants } from "@shared/cards/surface";

import { RichContentRenderer } from "@/features/chat/components/interface/RichContentRenderer";
import { ActionDetails } from "@/features/tasks/components/asks/ActionDetails";
import { ActionList } from "@/features/tasks/components/asks/ActionList";
import { AskMails } from "@/features/tasks/components/asks/AskMails";
import { ChoiceTable } from "@/features/tasks/components/asks/ChoiceTable";
import { DraftMail } from "@/features/tasks/components/asks/DraftMail";
import { Folded } from "@/features/tasks/components/asks/Folded";
import { AskFiles } from "@/features/tasks/components/asks/files/AskFiles";
import { WatchFacts } from "@/features/tasks/components/asks/WatchFacts";
import { MessageField } from "@/features/tasks/components/MessageField";
import { AskFilesContext } from "@/features/tasks/hooks/useAskFiles";
import type {
  FileEdits,
  OwnWords,
  Ticks,
} from "@/features/tasks/model/askEdits";
import { isYesNo, optionsOf } from "@/features/tasks/model/askModel";
import type {
  AskingTask,
  Rewrite,
} from "@/features/tasks/model/askModel.types";
import type { SameChange } from "@/features/tasks/model/sameChange";

const CARD = surfaceVariants();

/** Listed before the rest is asked for: a screenful on a page, a taste in a card. */
const SHOWN = { page: 10, card: 3, phone: 3 };

/** What GAIA found, then what you say yes to, pick from, answer or read, each in a card of its own. */
export function AskContent({
  task,
  ticks,
  found,
  size = "page",
  words,
  onWords,
  own,
  files,
  same,
  picked,
  onPick,
  onRewrite,
  onSay,
  onAskGaia,
}: {
  task: AskingTask;
  ticks: Ticks;
  /** What GAIA has to show for itself, when it takes more than a line. */
  found?: string;
  /** A page of its own, a card in the list, or a card for a thumb. */
  size?: keyof typeof SHOWN;
  /** What the mail says once you changed it. */
  words?: string;
  onWords: (words: string | undefined) => void;
  own?: OwnWords;
  /** Which files stay behind; unset where they can only be looked at. */
  files?: FileEdits;
  same?: SameChange;
  picked?: string;
  onPick: (choice: string) => void;
  /** Unset where GAIA is told what to change in another way. */
  onRewrite?: Rewrite;
  /** Tells GAIA in your own words, about one of several actions when its id is given; unset where that has a place of its own. */
  onSay?: (words: string, approvalIds?: string[]) => Promise<boolean>;
  /** Takes what you say of a result to the chat about it. */
  onAskGaia?: (text: string) => Promise<boolean>;
}) {
  const { ask, when } = task;
  const { draft, result, actions, mails } = ask;
  const { field, buttons } = ask.ways;
  const isWaiting = !ask.asked_back;
  // What a button says is no choice to pick; while GAIA replies there are no buttons to tell by.
  const isPicked = isWaiting
    ? buttons.some(({ needs }) => needs === "pick")
    : !isYesNo(task);
  const options = isPicked ? optionsOf(task) : [];
  const say = field && onSay && (
    <MessageField
      label={field.label}
      // Where words are the main answer, they get the room.
      size={optionsOf(task).length > 0 ? "md" : "lg"}
      onSend={onSay}
    />
  );
  /** Says what to do in place of one action that has no text to change. */
  const insteadOf = (id: string) =>
    field &&
    onSay && (
      <MessageField
        label={field.label}
        onSend={(words) => onSay(words, [id])}
      />
    );
  return (
    <AskFilesContext value={{ taskId: task.id, edits: files }}>
      {found && (
        <div className={CARD}>
          <Folded text={found}>
            <RichContentRenderer content={found} />
          </Folded>
        </div>
      )}
      {!result && ask.files.length > 0 && (
        <div className={CARD}>
          <AskFiles files={ask.files} />
        </div>
      )}
      {options.length > 0 && (
        <div className={surfaceVariants({ className: "space-y-3" })}>
          <ChoiceTable
            options={options}
            picked={picked}
            onPick={onPick}
            isSmall={size === "card"}
            isDisabled={!isWaiting}
          />
          {say}
        </div>
      )}
      {ask.kind === "question" && options.length === 0 && say}
      {draft && (
        <div className={CARD}>
          <DraftMail
            draft={draft}
            facts={ask.facts}
            words={words}
            onWords={onWords}
            onRewrite={onRewrite}
          />
        </div>
      )}
      {result && (
        <div className={surfaceVariants({ className: "space-y-4" })}>
          <RichContentRenderer content={result} />
          <AskFiles files={ask.files} />
          {onAskGaia && (
            <MessageField label="Ask GAIA about this" onSend={onAskGaia} />
          )}
        </div>
      )}
      {mails.length > 0 && (
        <AskMails
          task={task}
          isLostOnly={size !== "page"}
          own={own}
          onRewrite={onRewrite}
          onSay={onSay}
        />
      )}
      {/* The one that sends a mail again stands under that mail. */}
      {actions.length === 1 && mails.length === 0 && (
        <div className={CARD}>
          <ActionDetails
            action={actions[0]}
            words={own?.of(actions[0].id)}
            onWords={own && ((changed) => own.set(actions[0].id, changed))}
            onRewrite={onRewrite}
            instead={insteadOf(actions[0].id)}
          />
        </div>
      )}
      {actions.length > 1 && (
        <ActionList
          actions={actions}
          ticks={ticks}
          own={own}
          same={same}
          onRewrite={onRewrite}
          insteadOf={insteadOf}
          isFirstOpen={size === "page"}
          shown={SHOWN[size]}
        />
      )}
      {ask.kind === "blind" && when.watch && (
        <div className={CARD}>
          <WatchFacts watch={when.watch} />
        </div>
      )}
      {ask.kind === "blind" && say}
      {ask.problem && (
        <p role="alert" className="text-warning">
          {ask.problem}
        </p>
      )}
    </AskFilesContext>
  );
}

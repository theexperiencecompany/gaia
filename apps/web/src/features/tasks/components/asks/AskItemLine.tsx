"use client";

import { AppMark, AskMark } from "@/features/tasks/components/asks/AppMark";
import { AskCard } from "@/features/tasks/components/asks/AskCard";
import { AskLine } from "@/features/tasks/components/asks/AskLine";
import { QuickRepliesCard } from "@/features/tasks/components/asks/QuickRepliesCard";
import {
  dueWords,
  isQuickReplies,
  QUICK_REPLIES_QUESTION,
  quickRepliesLine,
} from "@/features/tasks/model/askModel";
import type { AskItem } from "@/features/tasks/model/askModel.types";

const MARK_SIZE = 24;

/** One thing that waits for you, wherever it is listed: its line, and the card it opens. */
export function AskItemLine({
  item,
  onOpenPage,
  ...line
}: {
  item: AskItem;
  isOpen: boolean;
  onToggle: () => void;
  onOpenPage: () => void;
}) {
  if (isQuickReplies(item))
    return (
      <AskLine
        {...line}
        mark={<AppMark id="gmail" size={MARK_SIZE} />}
        happened={quickRepliesLine(item)}
        question={QUICK_REPLIES_QUESTION}
      >
        <QuickRepliesCard item={item} onOpenPage={onOpenPage} />
      </AskLine>
    );
  return (
    <AskLine
      {...line}
      mark={<AskMark task={item} size={MARK_SIZE} />}
      happened={item.ask.happened}
      question={item.ask.prompt}
      due={dueWords(item)}
    >
      <AskCard task={item} onOpenPage={onOpenPage} />
    </AskLine>
  );
}

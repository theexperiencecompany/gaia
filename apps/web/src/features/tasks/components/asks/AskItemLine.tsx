"use client";

import { AppMark, AskMark } from "@/features/tasks/components/asks/AppMark";
import { AskCard } from "@/features/tasks/components/asks/AskCard";
import { AskLine } from "@/features/tasks/components/asks/AskLine";
import { MissedButtons } from "@/features/tasks/components/asks/MissedButtons";
import { QuickRepliesCard } from "@/features/tasks/components/asks/QuickRepliesCard";
import {
  dueWords,
  isQuickReplies,
  missedLine,
  wordsOf,
} from "@/features/tasks/model/askModel";
import type { AskItem } from "@/features/tasks/model/askModel.types";

const MARK_SIZE = 28;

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
        words={wordsOf(item)}
      >
        <QuickRepliesCard item={item} onOpenPage={onOpenPage} />
      </AskLine>
    );
  const { is_missed } = item.ask;
  return (
    <AskLine
      {...line}
      mark={<AskMark task={item} size={MARK_SIZE} />}
      words={wordsOf(item)}
      line={is_missed && !line.isOpen ? missedLine(item) : undefined}
      due={is_missed ? undefined : dueWords(item)}
      end={is_missed && !line.isOpen && <MissedButtons task={item} />}
    >
      <AskCard task={item} onOpenPage={onOpenPage} />
    </AskLine>
  );
}

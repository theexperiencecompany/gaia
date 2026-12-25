"use client";

import { useState } from "react";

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
import type {
  AskGroupView,
  AskItem,
} from "@/features/tasks/model/askModel.types";

const MARK_SIZE = 24;

/** Everything that waits for you, under what there is to do about it. One is open at a time. */
export function AskList({
  groups,
  onOpenPage,
}: {
  groups: AskGroupView[];
  onOpenPage: (item: AskItem) => void;
}) {
  const [openId, setOpenId] = useState<string>();
  const lineOf = (item: AskItem) => ({
    isOpen: item.id === openId,
    onToggle: () => setOpenId(item.id === openId ? undefined : item.id),
  });
  return (
    <div className="@container space-y-6">
      {groups.map((group) => (
        <section key={group.key} aria-labelledby={`asks-${group.key}`}>
          <h3
            id={`asks-${group.key}`}
            className="flex items-baseline gap-2 px-2 pb-1 text-base leading-6 font-medium text-ink"
          >
            {group.title}
            <span className="text-sm font-normal tabular-nums text-ink-faint">
              {group.items.length}
            </span>
          </h3>
          <ul>
            {group.items.map((item) =>
              isQuickReplies(item) ? (
                <AskLine
                  key={item.id}
                  {...lineOf(item)}
                  mark={<AppMark id="gmail" size={MARK_SIZE} />}
                  happened={quickRepliesLine(item)}
                  question={QUICK_REPLIES_QUESTION}
                >
                  <QuickRepliesCard
                    item={item}
                    onOpenPage={() => onOpenPage(item)}
                  />
                </AskLine>
              ) : (
                <AskLine
                  key={item.id}
                  {...lineOf(item)}
                  mark={<AskMark task={item} size={MARK_SIZE} />}
                  happened={item.ask.happened}
                  question={item.ask.prompt}
                  due={dueWords(item)}
                >
                  <AskCard task={item} onOpenPage={() => onOpenPage(item)} />
                </AskLine>
              ),
            )}
          </ul>
        </section>
      ))}
    </div>
  );
}

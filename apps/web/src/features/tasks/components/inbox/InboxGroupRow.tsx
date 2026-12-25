"use client";

import type { InboxGroup } from "@shared/api/generated";

import { Press } from "@/components/card-kit/press";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/components/shared/Unfold";
import { InboxMailRow } from "@/features/tasks/components/inbox/InboxMailRow";
import { GROUP_TITLES } from "@/features/tasks/model/inboxModel";
import { cn } from "@/lib/utils";

/** Who wrote in a group, named until the line is full. */
const NAMED = 4;

/** One group of mail as a line: what it is, how many, from whom; it opens to the mails. */
export function InboxGroupRow({
  group: { group, mails },
  isOpen,
  onToggle,
}: {
  group: InboxGroup;
  isOpen: boolean;
  onToggle: () => void;
}) {
  const from = [...new Set(mails.map((mail) => mail.from_name))];
  return (
    <li>
      <Press
        aria-expanded={isOpen}
        onPress={onToggle}
        className="-mx-2 flex h-9 w-[calc(100%+1rem)] items-center gap-2 rounded-lg px-2 text-left text-sm transition-colors hover:bg-tint"
      >
        <span className="shrink-0 text-ink">{GROUP_TITLES[group]}</span>
        <span className="shrink-0 tabular-nums text-ink-faint">
          {mails.length}
        </span>
        {!isOpen && (
          <span
            title={from.join(", ")}
            className="min-w-0 flex-1 truncate text-ink-faint"
          >
            {from.slice(0, NAMED).join(", ")}
          </span>
        )}
        <ChevronDown
          className={cn(
            "ml-auto size-4 shrink-0 text-ink-faint transition-transform",
            isOpen && "rotate-180",
          )}
        />
      </Press>
      <Unfold isOpen={isOpen}>
        <ul className="pb-2">
          {mails.map((mail) => (
            <InboxMailRow key={mail.id} mail={mail} />
          ))}
        </ul>
      </Unfold>
    </li>
  );
}

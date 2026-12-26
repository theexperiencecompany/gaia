"use client";

import type { InboxGroup } from "@shared/api/generated";

import { useState } from "react";

import { Press } from "@/components/card-kit/press";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/components/shared/Unfold";
import { GROUP_ICONS } from "@/features/tasks/components/inbox/groupIcons";
import { InboxMailRow } from "@/features/tasks/components/inbox/InboxMailRow";
import { GROUP_TITLES } from "@/features/tasks/model/inboxModel";
import { cn } from "@/lib/utils";

/** Enough to see what kind of mail it is without scrolling past it. */
const SHOWN = 6;

/** One group of mail as a line: what it is and how many; it opens to the mails. */
export function InboxGroupRow({
  group: { group, mails },
  isOpen,
  onToggle,
}: {
  group: InboxGroup;
  isOpen: boolean;
  onToggle: () => void;
}) {
  const [isWhole, setIsWhole] = useState(false);
  const Icon = GROUP_ICONS[group];
  return (
    <li>
      <Press
        aria-expanded={isOpen}
        onPress={onToggle}
        className="flex h-11 w-full items-center gap-3 rounded-md text-left text-sm"
      >
        <Icon className="size-4.5 shrink-0 text-ink-muted" />
        <span className="min-w-0 flex-1 truncate text-ink">
          {GROUP_TITLES[group]}
        </span>
        <span className="shrink-0 tabular-nums text-ink-muted">
          {mails.length}
        </span>
        <ChevronDown
          className={cn(
            "size-4 shrink-0 text-ink-faint transition-transform",
            isOpen && "rotate-180",
          )}
        />
      </Press>
      <Unfold isOpen={isOpen}>
        <ul className="pb-2">
          {(isWhole ? mails : mails.slice(0, SHOWN)).map((mail) => (
            <InboxMailRow key={mail.id} mail={mail} />
          ))}
        </ul>
        {!isWhole && mails.length > SHOWN && (
          <GaiaButton
            size="sm"
            variant="default-soft"
            fullWidth
            onPress={() => setIsWhole(true)}
            className="mb-4 text-sm"
          >
            Show the other {mails.length - SHOWN}
          </GaiaButton>
        )}
      </Unfold>
    </li>
  );
}

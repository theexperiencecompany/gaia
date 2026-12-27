"use client";

import { Skeleton, Spinner } from "@heroui/react";
import type { MailGroup } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";

import { InboxGroupRow } from "@/features/tasks/components/inbox/InboxGroupRow";
import { SectionTitle } from "@/features/tasks/components/SectionTitle";
import { useInboxMail } from "@/features/tasks/hooks/useInboxMail";

/** The mail that needs no task, by what it is. One group is open at a time. */
export function InboxGroups() {
  const { groups, isLoading, isSorting } = useInboxMail();
  const [open, setOpen] = useState<MailGroup>();
  return (
    <section>
      <header className="flex items-center gap-2">
        <SectionTitle>The rest of your mail</SectionTitle>
        <span className="text-sm text-ink-faint">
          Nothing here needs an answer
        </span>
        {isSorting && (
          <Spinner
            size="sm"
            aria-label="Sorting new mail"
            className="size-3.5"
          />
        )}
      </header>
      {isLoading && <Skeleton className="mt-2 h-8 rounded-lg" />}
      {!isLoading && groups.length === 0 && (
        <p className="py-1.5 text-sm text-ink-muted">
          {isSorting ? "Reading the last three days" : "Nothing new"}
        </p>
      )}
      <ul
        className={surfaceVariants({
          pad: "none",
          className: "mt-2 divide-y divide-line px-4 empty:hidden",
        })}
      >
        {groups.map((group) => (
          <InboxGroupRow
            key={group.group}
            group={group}
            isOpen={group.group === open}
            onToggle={() =>
              setOpen(group.group === open ? undefined : group.group)
            }
          />
        ))}
      </ul>
    </section>
  );
}

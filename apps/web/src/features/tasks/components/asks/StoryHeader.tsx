"use client";

import type { ReactNode } from "react";

import { Press } from "@/components/card-kit/press";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/components/shared/Unfold";
import { shortTime } from "@/features/tasks/model/askTime";
import { cn } from "@/lib/utils";

/** Who, what they did or said, and when, over what it opens to when there is more. */
export function StoryHeader({
  who,
  at,
  isOpen = false,
  onToggle,
  more,
  isCompact,
  said,
  children,
}: {
  who: string;
  at?: string | null;
  isOpen?: boolean;
  onToggle?: () => void;
  /** Unset when the line says it all. */
  more?: ReactNode;
  isCompact: boolean;
  /** Whole sentences of theirs, on lines of their own under the name. */
  said?: ReactNode;
  /** What they did, after their name. */
  children?: ReactNode;
}) {
  // The first line stands level with the mark beside it.
  const row = cn("flex w-full items-start gap-2", !isCompact && "py-1");
  const line = (
    <>
      <span className="min-w-0 wrap-anywhere">
        <bdi className="mr-1 font-medium text-ink">{who}</bdi> {children}
      </span>
      {more && (
        <ChevronDown
          className={cn(
            "mt-1 size-4 shrink-0 text-ink-muted transition-transform",
            isOpen && "rotate-180",
          )}
        />
      )}
      {at && (
        <time
          dateTime={at}
          className="ml-auto shrink-0 pl-2 text-sm leading-6 tabular-nums text-ink-muted"
        >
          {shortTime(at)}
        </time>
      )}
    </>
  );
  const words = said && (
    <p dir="auto" className="text-ink wrap-anywhere">
      {said}
    </p>
  );
  if (!more)
    return (
      <>
        <p className={row}>{line}</p>
        {words}
      </>
    );
  return (
    <>
      <Press
        aria-expanded={isOpen}
        onPress={onToggle}
        className={cn(row, "rounded-md text-left")}
      >
        {line}
      </Press>
      {words}
      <Unfold isOpen={isOpen}>
        <div className="pt-2">{more}</div>
      </Unfold>
    </>
  );
}

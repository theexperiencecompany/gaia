"use client";

import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/features/tasks/components/asks/Unfold";
import { titleWhenClipped } from "@/features/tasks/components/clippedTitle";
import type { DueWords } from "@/features/tasks/model/askModel.types";
import { cn } from "@/lib/utils";

/** One line of the list: what happened, then the question. Pressing it opens the rest underneath. */
export function AskLine({
  mark,
  happened,
  question,
  due,
  isOpen,
  onToggle,
  children,
}: {
  mark: ReactNode;
  happened?: string | null;
  question: string;
  due?: DueWords;
  isOpen: boolean;
  onToggle: () => void;
  /** The card it opens. */
  children: ReactNode;
}) {
  return (
    <li>
      <div className="relative" onPointerEnter={titleWhenClipped}>
        <GaiaButton
          aria-expanded={isOpen}
          aria-label={[happened, question].filter(Boolean).join(" ")}
          variant="row"
          shape="md"
          inset="none"
          onPress={onToggle}
          className="absolute inset-0 h-full w-full min-w-0"
        />
        <div className="pointer-events-none relative flex min-h-11 items-center gap-3 px-2 py-2">
          <span className="flex size-7 shrink-0 items-center justify-center">
            {mark}
          </span>
          <p
            dir="auto"
            className="flex min-w-0 flex-1 gap-x-1 text-sm leading-5 rtl:justify-end @max-md:flex-wrap"
          >
            {happened && (
              <span
                data-full={happened}
                className="truncate text-ink-muted @max-md:line-clamp-2 @max-md:whitespace-normal"
              >
                {happened}
              </span>
            )}
            {/* A long sentence gives way before the question does. */}
            <span
              data-full={question}
              className="max-w-full shrink-0 truncate text-ink @max-md:line-clamp-3 @max-md:whitespace-normal"
            >
              {question}
            </span>
          </p>
          {due && (
            <span
              className={cn(
                "shrink-0 text-xs tabular-nums",
                due.isPressing ? "text-warning" : "text-ink-muted",
              )}
            >
              {due.text}
            </span>
          )}
          <ChevronDown
            className={cn(
              "size-4 shrink-0 text-ink-faint transition-transform",
              isOpen && "rotate-180",
            )}
          />
        </div>
      </div>
      <Unfold isOpen={isOpen}>
        <div className="pt-1 pr-2 pb-4 pl-12 @max-md:pl-2">{children}</div>
      </Unfold>
    </li>
  );
}

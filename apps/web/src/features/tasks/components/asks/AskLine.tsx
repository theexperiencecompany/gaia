"use client";

import { Calendar03Icon } from "@icons";
import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/components/shared/Unfold";
import { MetaChip } from "@/features/tasks/components/MetaChip";
import { lineOf } from "@/features/tasks/model/askModel";
import type { AskWords, DueWords } from "@/features/tasks/model/askModel.types";
import { cn } from "@/lib/utils";

/** One ask in the list: what it is about, and under it what is asked. Pressing it opens the rest underneath. */
export function AskLine({
  mark,
  words,
  line,
  due,
  end,
  isOpen,
  onToggle,
  children,
}: {
  mark: ReactNode;
  words: AskWords;
  /** Stands in place of what is asked, where something else matters more. */
  line?: string;
  due?: DueWords;
  /** What can be done about it without opening it. */
  end?: ReactNode;
  isOpen: boolean;
  onToggle: () => void;
  /** The card it opens. */
  children: ReactNode;
}) {
  const { about, happened, question } = words;
  const asked = [line, happened, question].filter(Boolean).join(" ");
  return (
    <li>
      <div className="relative">
        <GaiaButton
          aria-expanded={isOpen}
          aria-label={[about, asked, due?.text].filter(Boolean).join(" ")}
          variant="row"
          inset="none"
          onPress={onToggle}
          className="absolute inset-0 h-full w-full min-w-0"
        />
        <div className="pointer-events-none relative flex items-center gap-3 px-2 py-2.5">
          <span className="flex size-7 shrink-0 items-center justify-center">
            {mark}
          </span>
          <div className="flex min-w-0 flex-1 items-center gap-3 text-sm leading-5 @max-md:flex-col @max-md:items-start @max-md:gap-1.5">
            <div className="min-w-0 flex-1">
              <p
                dir="auto"
                className="truncate text-left font-medium text-ink @max-xl:line-clamp-2 @max-xl:whitespace-normal"
              >
                {about}
              </p>
              {/* Its card does not say again what is asked, so opened it is there whole. */}
              <p
                dir="auto"
                className={cn(
                  "text-left text-ink-muted",
                  isOpen ? "wrap-anywhere" : "max-w-md truncate",
                )}
              >
                {line ?? (isOpen ? asked : lineOf(words))}
              </p>
            </div>
            {due && (
              <span className="shrink-0">
                <MetaChip
                  tone={due.isPressing ? "warning" : "default"}
                  icon={<Calendar03Icon className="size-3.5" />}
                >
                  {due.text}
                </MetaChip>
              </span>
            )}
            {end && <div className="pointer-events-auto shrink-0">{end}</div>}
          </div>
          <ChevronDown
            className={cn(
              "size-4 shrink-0 text-ink-faint transition-transform",
              isOpen && "rotate-180",
            )}
          />
        </div>
      </div>
      <Unfold isOpen={isOpen}>
        <div className="pt-1 pr-2 pb-4 pl-12 @max-xl:pl-2">{children}</div>
      </Unfold>
    </li>
  );
}

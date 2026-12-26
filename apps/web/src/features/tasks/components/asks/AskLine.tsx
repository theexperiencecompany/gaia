"use client";

import { Calendar03Icon } from "@icons";
import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/components/shared/Unfold";
import { titleWhenClipped } from "@/features/tasks/components/clippedTitle";
import { MetaChip } from "@/features/tasks/components/MetaChip";
import type { AskWords, DueWords } from "@/features/tasks/model/askModel.types";
import { cn } from "@/lib/utils";

/** One ask in the list: what it is about, and under it what is asked. Pressing it opens the rest underneath. */
export function AskLine({
  mark,
  words: { about, happened, question },
  due,
  isOpen,
  onToggle,
  children,
}: {
  mark: ReactNode;
  words: AskWords;
  due?: DueWords;
  isOpen: boolean;
  onToggle: () => void;
  /** The card it opens. */
  children: ReactNode;
}) {
  const asked = [happened, question].filter(Boolean).join(" ");
  return (
    <li>
      <div className="relative" onPointerEnter={titleWhenClipped}>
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
                data-full={about}
                className="truncate text-left font-medium text-ink @max-xl:line-clamp-2 @max-xl:whitespace-normal"
              >
                {about}
              </p>
              <p
                dir="auto"
                data-full={asked}
                className="truncate text-left text-ink-muted @max-xl:line-clamp-2 @max-xl:whitespace-normal"
              >
                {asked}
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

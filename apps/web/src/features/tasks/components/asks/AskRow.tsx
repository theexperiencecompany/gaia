"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { AskMark } from "@/features/tasks/components/asks/AppMark";
import { AskCard } from "@/features/tasks/components/asks/AskCard";
import { Unfold } from "@/features/tasks/components/asks/Unfold";
import { titleWhenClipped } from "@/features/tasks/components/clippedTitle";
import { type AskingTask, dueWords } from "@/features/tasks/model/askModel";
import { cn } from "@/lib/utils";

/** One thing that waits for you: what happened, then the question. Pressing it opens the rest underneath. */
export function AskRow({
  task,
  isOpen,
  onToggle,
  onOpenPage,
}: {
  task: AskingTask;
  isOpen: boolean;
  onToggle: () => void;
  onOpenPage: () => void;
}) {
  const { ask } = task;
  const due = dueWords(task);
  const line = [ask.happened, ask.prompt].filter(Boolean).join(" ");
  return (
    <li>
      <div className="relative" onPointerEnter={titleWhenClipped}>
        <GaiaButton
          aria-expanded={isOpen}
          aria-label={line}
          variant="row"
          shape="md"
          inset="none"
          onPress={onToggle}
          className="absolute inset-0 h-full w-full min-w-0"
        />
        <div className="pointer-events-none relative flex min-h-11 items-center gap-3 px-2 py-2">
          <span className="flex size-7 shrink-0 items-center justify-center">
            <AskMark task={task} size={24} />
          </span>
          <p
            dir="auto"
            className="flex min-w-0 flex-1 gap-x-1 text-sm leading-5 rtl:justify-end @max-md:flex-wrap"
          >
            {ask.happened && (
              <span
                data-full={ask.happened}
                className="truncate text-ink-muted @max-md:line-clamp-2 @max-md:whitespace-normal"
              >
                {ask.happened}
              </span>
            )}
            {/* A long sentence gives way; the question is always read whole. */}
            <span className="shrink-0 text-ink @max-md:shrink">
              {ask.prompt}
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
        <div className="pt-1 pr-2 pb-4 pl-12 @max-md:pl-2">
          <AskCard task={task} onOpenPage={onOpenPage} />
        </div>
      </Unfold>
    </li>
  );
}

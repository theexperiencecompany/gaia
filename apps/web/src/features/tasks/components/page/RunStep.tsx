"use client";

import { AlertCircleIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { type ReactNode, useState } from "react";

import { RichContentRenderer } from "@/features/chat/components/interface/RichContentRenderer";
import { AppIcon } from "@/features/tasks/components/AppIcon";
import { StoryHeader } from "@/features/tasks/components/asks/StoryHeader";
import { StoryLine } from "@/features/tasks/components/asks/StoryLine";
import { plainText } from "@/features/tasks/model/plainText";
import type { TaskRun } from "@/features/tasks/model/taskModel.types";
import { cn } from "@/lib/utils";

/** What came of a run in a line, and the rest it opens to. */
function toldBy({ summary }: TaskRun): { line: string; rest: string } {
  const [line, ...rest] = summary.trim().split("\n");
  return { line: plainText(line), rest: rest.join("\n").trim() };
}

/** One time GAIA worked on a task: what came of it in a line, and what it did behind it. */
export function RunStep({
  run,
  isLast = false,
  children,
}: {
  run: TaskRun;
  /** Where the task stands now, so its story ends here. */
  isLast?: boolean;
  /** What follows from it. */
  children?: ReactNode;
}) {
  const [isOpen, setIsOpen] = useState(false);
  const { line, rest } = toldBy(run);
  const hasMore = Boolean(rest || run.trace.length > 0);
  return (
    <StoryLine
      isLast={isLast}
      mark={
        run.outcome === "failed" ? (
          <AlertCircleIcon className="size-5 text-danger" />
        ) : (
          <span className="size-2 rounded-full bg-ink-faint" />
        )
      }
    >
      <StoryHeader
        who={run.outcome === "stopped" ? "You" : "GAIA"}
        at={run.startedAt}
        isCompact={false}
        isOpen={isOpen}
        onToggle={() => setIsOpen(!isOpen)}
        more={
          hasMore && (
            <div
              className={surfaceVariants({
                tone: "panel",
                className: "space-y-4",
              })}
            >
              {rest && <RichContentRenderer content={rest} />}
              {run.trace.length > 0 && (
                <ol
                  aria-label="What GAIA did"
                  className={cn(
                    "space-y-1.5",
                    rest && "border-t border-line pt-3",
                  )}
                >
                  {run.trace.map((call) => (
                    <li
                      key={call.id}
                      className={cn(
                        "flex items-start gap-2.5 text-sm leading-5",
                        call.hasFailed ? "text-danger" : "text-ink-muted",
                      )}
                    >
                      <span className="flex h-5 shrink-0 items-center">
                        <AppIcon id={call.app} size={14} />
                      </span>
                      {call.text}
                    </li>
                  ))}
                </ol>
              )}
            </div>
          )
        }
      >
        <span className={isLast ? "text-ink" : "text-ink-muted"}>{line}</span>
      </StoryHeader>
      {children}
    </StoryLine>
  );
}

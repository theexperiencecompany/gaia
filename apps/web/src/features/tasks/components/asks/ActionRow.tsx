"use client";

import type { AskAction } from "@shared/api/generated";

import { Press } from "@/components/card-kit/press";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/components/shared/Unfold";
import { ActionDetails } from "@/features/tasks/components/asks/ActionDetails";
import TaskCheckbox from "@/features/tasks/components/TaskCheckbox";
import { cn } from "@/lib/utils";

/** One action as a line you can untick, which opens to what it says when the line does not say it all. */
export function ActionRow({
  action,
  isTicked,
  onTick,
  isOpen,
  onOpen,
}: {
  action: AskAction;
  isTicked: boolean;
  onTick: () => void;
  isOpen: boolean;
  onOpen: () => void;
}) {
  const headline = (
    <span dir="auto" title={action.headline} className="truncate text-ink">
      {action.headline}
    </span>
  );
  return (
    <li className="flex gap-3">
      <TaskCheckbox
        label={action.headline}
        isSelected={isTicked}
        onChange={onTick}
        isSubtask
        className="mt-3"
      />
      <div className={cn("min-w-0 flex-1", !isTicked && "opacity-45")}>
        {action.details.length === 0 ? (
          <p className="flex h-11 items-center">{headline}</p>
        ) : (
          <>
            <Press
              aria-expanded={isOpen}
              onPress={onOpen}
              className="flex h-11 w-full items-center gap-3 rounded-md text-left"
            >
              {headline}
              <ChevronDown
                className={cn(
                  "ml-auto size-4 shrink-0 text-ink-faint transition-transform",
                  isOpen && "rotate-180",
                )}
              />
            </Press>
            <Unfold isOpen={isOpen}>
              <div className="pt-1 pb-3">
                <ActionDetails details={action.details} />
              </div>
            </Unfold>
          </>
        )}
      </div>
    </li>
  );
}

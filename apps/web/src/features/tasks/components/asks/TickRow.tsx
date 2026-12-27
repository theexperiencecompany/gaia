"use client";

import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";

import { Press } from "@/components/card-kit/press";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/components/shared/Unfold";
import { AppMark } from "@/features/tasks/components/asks/AppMark";
import TaskCheckbox from "@/features/tasks/components/TaskCheckbox";
import { cn } from "@/lib/utils";

/** One of several things a yes is for, as a card: tick it or leave it out, and open it to all of it. */
export function TickRow({
  label,
  isTicked,
  onTick,
  app,
  title,
  about,
  aside,
  isChanged,
  isOpen,
  onOpen,
  glance,
  children,
}: {
  /** What the tick is for. */
  label: string;
  /** Unset where nobody chose, so there is no tick. */
  isTicked?: boolean;
  /** Unset where it can only be read. */
  onTick?: () => void;
  /** The app it acts in, where the rows act in different ones. */
  app?: string | null;
  title: string;
  about?: string;
  /** Said quietly at the far end: the address behind a name. */
  aside?: string;
  isChanged: boolean;
  isOpen: boolean;
  onOpen: () => void;
  /** Shown under the heading while it is closed. */
  glance?: ReactNode;
  /** What it opens to. */
  children: ReactNode;
}) {
  return (
    <li className={surfaceVariants({ pad: "none", className: "px-4" })}>
      <div className="flex items-center gap-3">
        {isTicked !== undefined && (
          <TaskCheckbox
            label={label}
            isSelected={isTicked}
            onChange={() => onTick?.()}
            isReadOnly={!onTick}
            isSubtask
          />
        )}
        <Press
          aria-expanded={isOpen}
          onPress={onOpen}
          className={cn(
            "flex min-h-12 min-w-0 flex-1 items-center gap-2.5 rounded-md text-left",
            isTicked === false && "opacity-45",
          )}
        >
          {app && <AppMark id={app} size={20} />}
          <span className="flex min-w-0 flex-1 items-center gap-2.5 @max-md:flex-col @max-md:items-start @max-md:gap-0 @max-md:py-2.5">
            <span
              dir="auto"
              title={title}
              className={cn(
                "max-w-full truncate font-medium text-ink @max-md:line-clamp-3 @max-md:whitespace-normal",
                // With nothing beside it, it has the whole row.
                about && "shrink-0 @md:max-w-1/2",
              )}
            >
              {title}
            </span>
            {about && (
              <span
                dir="auto"
                title={about}
                className="max-w-full truncate text-ink-muted @max-md:line-clamp-2 @max-md:whitespace-normal"
              >
                {about}
              </span>
            )}
            {aside && isOpen && (
              <span className="text-sm wrap-anywhere text-ink-faint @md:hidden">
                {aside}
              </span>
            )}
          </span>
          <span className="ml-auto flex max-w-1/2 shrink-0 items-center gap-2 pl-2">
            {aside && (
              <span
                title={aside}
                className="truncate text-sm text-ink-faint @max-md:hidden"
              >
                {aside}
              </span>
            )}
            {isChanged && <span className="text-sm text-accent">Changed</span>}
            <ChevronDown
              className={cn(
                "size-4 text-ink-muted transition-transform",
                isOpen && "rotate-180",
              )}
            />
          </span>
        </Press>
      </div>
      {glance && !isOpen && (
        <div
          className={cn(
            "-mt-1.5 pb-3 pl-7",
            isTicked === false && "opacity-45",
          )}
        >
          {glance}
        </div>
      )}
      <Unfold isOpen={isOpen}>
        <div className="pb-4 pl-7 @max-md:pl-0">{children}</div>
      </Unfold>
    </li>
  );
}

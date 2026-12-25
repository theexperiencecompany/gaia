"use client";

import { type ReactNode, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/components/shared/Unfold";
import { cn } from "@/lib/utils";

/** One part of Home that folds: its name, how many, then its rows. */
export function HomeSection({
  title,
  count,
  startsOpen = true,
  action,
  children,
}: {
  title: string;
  count?: number;
  startsOpen?: boolean;
  /** Sits beside the name, and keeps its own press. */
  action?: ReactNode;
  children: ReactNode;
}) {
  const [isOpen, setIsOpen] = useState(startsOpen);
  return (
    <section aria-label={title}>
      <div className="flex items-center gap-2 pb-1">
        <GaiaButton
          variant="text"
          aria-expanded={isOpen}
          onPress={() => setIsOpen(!isOpen)}
          className="h-8 gap-2 text-base font-medium"
        >
          {title}
          {count !== undefined && (
            <span className="text-sm font-normal tabular-nums text-ink-faint">
              {count}
            </span>
          )}
          <ChevronDown
            className={cn(
              "size-4 text-ink-faint transition-transform",
              !isOpen && "-rotate-90",
            )}
          />
        </GaiaButton>
        {action && <div className="ml-auto">{action}</div>}
      </div>
      <Unfold isOpen={isOpen}>{children}</Unfold>
    </section>
  );
}

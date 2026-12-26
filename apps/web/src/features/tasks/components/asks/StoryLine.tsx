import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/** One step of a story on its line: a mark, what it says, and the line down to the next step. */
export function StoryLine({
  mark,
  isLast = false,
  isCompact = false,
  children,
}: {
  mark: ReactNode;
  /** Nothing comes after it, so the line ends here. */
  isLast?: boolean;
  /** Inside a card, where everything is a size smaller. */
  isCompact?: boolean;
  children: ReactNode;
}) {
  return (
    <li
      className={cn(
        "relative flex",
        isCompact ? "gap-3" : "gap-4",
        !isLast && (isCompact ? "pb-4" : "pb-6"),
      )}
    >
      {!isLast && (
        <span
          aria-hidden
          className={cn(
            "absolute bottom-1 w-px bg-line-strong",
            isCompact ? "top-7 left-3" : "top-9 left-4",
          )}
        />
      )}
      <span
        className={cn(
          "flex shrink-0 items-center justify-center",
          isCompact ? "size-6" : "size-8",
        )}
      >
        {mark}
      </span>
      <div className="min-w-0 flex-1">{children}</div>
    </li>
  );
}

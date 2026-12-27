import type { ReactNode } from "react";

import { SectionTitle } from "@/features/tasks/components/SectionTitle";

/** One part of a task's page under its own small name. */
export function Part({
  title,
  after,
  children,
}: {
  title: string;
  /** Said at the far end of the name. */
  after?: string;
  children: ReactNode;
}) {
  return (
    <section aria-label={title} className="space-y-2">
      <header className="flex items-baseline justify-between gap-3">
        <SectionTitle>{title}</SectionTitle>
        {after && (
          <span className="text-sm tabular-nums text-ink-faint">{after}</span>
        )}
      </header>
      {children}
    </section>
  );
}

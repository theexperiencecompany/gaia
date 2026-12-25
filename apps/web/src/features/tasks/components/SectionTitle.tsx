import type { ReactNode } from "react";

/** The name of a part of the panel, with its count at the far end when it has one. */
export function SectionTitle({
  children,
  count,
}: {
  children: ReactNode;
  count?: string;
}) {
  return (
    <h3 className="flex h-8 items-center justify-between gap-2 text-sm font-medium text-ink-muted">
      {children}
      {count !== undefined && (
        <span className="font-normal tabular-nums text-ink-faint">{count}</span>
      )}
    </h3>
  );
}

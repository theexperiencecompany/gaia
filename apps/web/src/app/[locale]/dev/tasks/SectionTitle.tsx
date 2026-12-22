import type { ReactNode } from "react";

/** The name of a part of the panel, with its count at the far end. */
export function SectionTitle({
  children,
  count,
}: {
  children: ReactNode;
  count?: string;
}) {
  return (
    <h3 className="flex h-8 items-center justify-between gap-2 text-[13px] font-medium text-zinc-400">
      {children}
      {count && (
        <span className="font-normal tabular-nums text-zinc-500">{count}</span>
      )}
    </h3>
  );
}

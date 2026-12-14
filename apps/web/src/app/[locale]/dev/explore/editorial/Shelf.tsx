import type { ReactNode } from "react";

/** A heading, its count and an optional quiet action, then its content: no rule, no description. */
export function Shelf({
  id,
  title,
  count,
  action,
  children,
}: {
  id: string;
  title: string;
  count?: number;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={`shelf-${id}`} className="space-y-4">
      <div className="flex h-8 items-center gap-2">
        <h2
          id={`shelf-${id}`}
          className="text-[19px] font-semibold tracking-[-0.015em] text-zinc-50"
        >
          {title}
        </h2>
        {count !== undefined && (
          <span className="text-[15px] tabular-nums text-zinc-600">
            {count}
          </span>
        )}
        {action && <span className="ml-auto">{action}</span>}
      </div>
      {children}
    </section>
  );
}

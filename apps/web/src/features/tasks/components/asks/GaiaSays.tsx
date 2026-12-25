import type { ReactNode } from "react";

import { AppMark } from "@/features/tasks/components/asks/AppMark";

/** GAIA's part of an ask's page: a line of its own, then what it prepared. */
export function GaiaSays({
  line,
  children,
}: {
  line?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex gap-4">
      <AppMark id="gaia" size={36} />
      <div className="min-w-0 flex-1 space-y-3">
        <p
          dir="auto"
          className="flex min-h-9 flex-wrap items-center gap-x-2 text-base leading-6 text-ink"
        >
          <span className="font-medium">GAIA</span>
          {line && <span>{line}</span>}
        </p>
        {children}
      </div>
    </div>
  );
}

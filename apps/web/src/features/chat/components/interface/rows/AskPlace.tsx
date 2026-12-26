import type { ReactNode } from "react";

/** Where a card of what GAIA asked stands in a chat: in line with GAIA's messages, beside the lane of its picture. */
export function AskPlace({
  isCompact = false,
  children,
}: Readonly<{ isCompact?: boolean; children: ReactNode }>) {
  return (
    <div className={isCompact ? "mt-1.5" : "mt-1.5 pl-avatar-lane max-sm:pl-0"}>
      <div className="max-w-2xl">{children}</div>
    </div>
  );
}

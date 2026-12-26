import type { ReactNode } from "react";

/** An icon on a square the size of an app's, for what came from no app. */
export function MarkTile({
  size,
  children,
}: {
  size: number;
  children: ReactNode;
}) {
  // An app's icon keeps this much room round it inside the same square.
  const inner = Math.round(size * 0.84);
  return (
    <span
      style={{ width: inner, height: inner }}
      className="flex shrink-0 items-center justify-center rounded-lg bg-tint text-ink-muted [&_svg]:size-3/5"
    >
      {children}
    </span>
  );
}

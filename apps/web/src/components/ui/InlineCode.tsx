import type { ReactNode } from "react";

export default function InlineCode({
  children,
}: Readonly<{ children: ReactNode }>) {
  return (
    <code className="rounded bg-card px-2 py-1 text-sm text-accent">
      {children}
    </code>
  );
}

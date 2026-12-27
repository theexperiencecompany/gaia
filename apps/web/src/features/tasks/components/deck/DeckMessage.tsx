import type { ReactNode } from "react";

import { LinkButton } from "@/components/shared/LinkButton";
import { TASKS_PATH } from "@/features/tasks/constants";

/** A page with no cards: nothing waits, or the link does not open. */
export function DeckMessage({
  title,
  line,
  children,
}: {
  title: string;
  line: string;
  /** What can still be done about the last one. */
  children?: ReactNode;
}) {
  return (
    <main className="relative mx-auto flex h-dvh w-full max-w-md flex-col items-center justify-center gap-1.5 px-6 text-center">
      <h1 className="text-xl font-medium text-ink-strong">{title}</h1>
      <p className="text-base text-ink-muted">{line}</p>
      <LinkButton href={TASKS_PATH} variant="default-soft" className="mt-5">
        Open GAIA
      </LinkButton>
      {children && <div className="absolute bottom-10 text-sm">{children}</div>}
    </main>
  );
}

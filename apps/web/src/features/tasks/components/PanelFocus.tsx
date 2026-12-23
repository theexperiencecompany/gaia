"use client";

import { type ReactNode, useEffect, useRef } from "react";

/** Moves the keyboard into the sidebar with the task it opened, and back to the row when it closes. */
export function PanelFocus({
  taskId,
  children,
}: {
  taskId: string;
  children: ReactNode;
}) {
  const panel = useRef<HTMLElement>(null);
  const cameFrom = useRef<HTMLElement>(null);

  useEffect(() => {
    const active = document.activeElement;
    if (
      active instanceof HTMLElement &&
      active !== document.body &&
      !panel.current?.contains(active)
    )
      cameFrom.current = active;
    panel.current?.focus({ preventScroll: true });
  }, [taskId]);
  useEffect(() => () => cameFrom.current?.focus({ preventScroll: true }), []);

  return (
    <section
      ref={panel}
      tabIndex={-1}
      aria-label="Task"
      className="h-full outline-none"
    >
      {children}
    </section>
  );
}

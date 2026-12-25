"use client";

import { type ReactNode, useState } from "react";

import { cn } from "@/lib/utils";

/** Grows what is under a row in place, and folds it back. Once opened it stays, so words being written are kept. */
export function Unfold({
  isOpen,
  children,
}: {
  isOpen: boolean;
  children: ReactNode;
}) {
  const [wasOpened, setWasOpened] = useState(isOpen);
  if (isOpen && !wasOpened) setWasOpened(true);
  return (
    <div
      className={cn(
        "grid transition-[grid-template-rows,opacity] duration-200 ease-out motion-reduce:transition-none",
        isOpen ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0",
      )}
    >
      <div inert={!isOpen} className="min-h-0 overflow-hidden">
        {wasOpened && children}
      </div>
    </div>
  );
}

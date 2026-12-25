import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

interface TileProps {
  /** The trait in a few words; the rest of the sentence follows it, quieter. */
  title: string;
  text: string;
  className?: string;
  children: ReactNode;
}

/** One trait: a sentence, and one thing to look at. */
export function Tile({
  title,
  text,
  className,
  children,
}: Readonly<TileProps>) {
  return (
    <li
      className={cn(
        "relative flex min-h-120 flex-col overflow-hidden rounded-5xl bg-panel",
        className,
      )}
    >
      <p className="max-w-sm text-pretty px-9 pt-9 title-tile text-ink-faint">
        <span className="text-ink-strong">{title}</span> {text}
      </p>
      {children}
    </li>
  );
}

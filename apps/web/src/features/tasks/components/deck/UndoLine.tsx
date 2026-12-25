"use client";

import { useEffect } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { HOLD_MS } from "@/features/tasks/constants";
import type { Undoable } from "@/features/tasks/hooks/useDeck";

/** What was just answered, and the way back while it is still held. */
export function UndoLine({
  undoable,
  onUndo,
  onOver,
}: {
  undoable: Undoable;
  onUndo: (undoable: Undoable) => Promise<void>;
  onOver: () => void;
}) {
  useEffect(() => {
    const over = setTimeout(onOver, HOLD_MS);
    return () => clearTimeout(over);
    // One hold a line: the clock starts when it shows, however often its parent draws.
  }, []);
  return (
    <span className="flex min-w-0 items-center gap-1.5" role="status">
      <span className="truncate text-ink">{undoable.message}</span>
      <GaiaButton
        size="sm"
        shape="pill"
        variant="default-solid"
        onPress={() => void onUndo(undoable)}
      >
        Undo
      </GaiaButton>
    </span>
  );
}

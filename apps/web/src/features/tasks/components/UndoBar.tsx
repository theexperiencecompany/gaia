"use client";

import { Tick02Icon } from "@icons";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { useEffect } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { HOLD_MS } from "@/features/tasks/constants";
import { useTakeBack } from "@/features/tasks/hooks/useTakeBack";
import { type Offered, useUndoStore } from "@/features/tasks/stores/undoStore";

/** The line itself: what was done, and Undo. */
export function UndoPill({
  message,
  onUndo,
}: {
  message: string;
  onUndo?: () => void;
}) {
  return (
    <div className="pointer-events-auto flex h-10 max-w-full items-center gap-2 rounded-full bg-raised pr-1 pl-3.5 text-sm text-ink">
      <Tick02Icon className="size-4 shrink-0 text-success" />
      <span className="truncate">{message}</span>
      <GaiaButton
        size="sm"
        variant="default-soft"
        onPress={onUndo}
        className="ml-1 text-sm"
      >
        Undo
      </GaiaButton>
    </div>
  );
}

function HeldOffer({ offered }: { offered: Offered }) {
  const forget = useUndoStore((state) => state.forget);
  const takeBack = useTakeBack();
  const { id, message } = offered;
  useEffect(() => {
    const over = setTimeout(() => forget(id), HOLD_MS);
    return () => clearTimeout(over);
  }, [forget, id]);
  return (
    <m.div
      role="status"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: 8 }}
      transition={{ duration: 0.2, ease: "easeOut" }}
    >
      <UndoPill
        message={message}
        onUndo={() => {
          forget(id);
          void takeBack(offered.takeBack);
        }}
      />
    </m.div>
  );
}

/** What you just did, and the way back while it is held: a small line where your buttons are. */
export function UndoBar() {
  const offered = useUndoStore((state) => state.offered);
  const addBar = useUndoStore((state) => state.addBar);
  useEffect(addBar, [addBar]);
  return (
    <div className="pointer-events-none flex h-10 justify-center px-4">
      <AnimatePresence mode="wait">
        {offered && <HeldOffer key={offered.id} offered={offered} />}
      </AnimatePresence>
    </div>
  );
}

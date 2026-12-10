"use client";

import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ActionItemBody } from "./ActionItemBody";
import type { ActionItem } from "./fixtures";
import { ITEM_META } from "./itemMeta";
import { AllClear, KindTile } from "./shared";
import { useActionItems } from "./useActionItems";

interface VariantFocusProps {
  items: readonly ActionItem[];
}

interface ProgressBarsProps {
  allItems: readonly ActionItem[];
  filledCount: number;
}

function ProgressBars({ allItems, filledCount }: ProgressBarsProps) {
  return (
    <div className="flex gap-1.5" aria-hidden>
      {allItems.map((item, index) => (
        <span
          key={item.id}
          className={`h-1 flex-1 rounded-full transition-colors duration-200 ${
            index < filledCount ? "bg-primary" : "bg-zinc-800"
          }`}
        />
      ))}
    </div>
  );
}

/** One item at a time, with progress; skip moves on, dismiss removes. */
export function VariantFocus({ items: initial }: VariantFocusProps) {
  const { items, dismiss } = useActionItems(initial);
  const [position, setPosition] = useState(0);
  const index = items.length > 0 ? position % items.length : 0;
  const current = items[index] ?? null;

  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-md flex-col px-4">
      <header className="pt-8 pb-6">
        <ProgressBars
          allItems={initial}
          filledCount={initial.length - items.length + index + 1}
        />
        {current && (
          <div className="mt-4 flex items-center justify-between text-sm">
            <span className="flex items-center gap-2.5 text-zinc-200">
              <KindTile kind={current.kind} />
              <span className="font-medium">
                {ITEM_META[current.kind].label}
              </span>
            </span>
            <span className="tabular-nums text-zinc-500">
              {index + 1} of {items.length}
            </span>
          </div>
        )}
      </header>

      <main className="flex-1">
        <AnimatePresence mode="wait" initial={false}>
          {current ? (
            <m.div
              key={current.id}
              initial={{ opacity: 0, x: 24 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: -24 }}
              transition={{ duration: 0.18, ease: [0.23, 1, 0.32, 1] }}
            >
              <h1 className="mb-1 text-balance text-xl font-semibold tracking-tight text-zinc-50">
                {current.title}
              </h1>
              <p className="mb-5 text-sm text-zinc-500">{current.summary}</p>
              <ActionItemBody item={current} />
            </m.div>
          ) : (
            <m.div
              key="clear"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
            >
              <AllClear />
            </m.div>
          )}
        </AnimatePresence>
      </main>

      {current && (
        <footer className="sticky bottom-0 -mx-4 flex gap-2 bg-zinc-950/90 px-4 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))] backdrop-blur">
          <GaiaButton
            fullWidth
            variant="default-soft"
            isDisabled={items.length < 2}
            onPress={() => setPosition((value) => value + 1)}
          >
            Skip for now
          </GaiaButton>
          <GaiaButton
            fullWidth
            variant="ghost"
            tone="faint"
            onPress={() => dismiss(current.id)}
          >
            Dismiss
          </GaiaButton>
        </footer>
      )}
    </div>
  );
}

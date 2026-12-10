"use client";

import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { ActionItemBody } from "./ActionItemBody";
import type { ActionItem } from "./fixtures";
import { countThings } from "./itemMeta";
import { AllClear, ItemTitleRow, PageHeader } from "./shared";
import { useActionItems } from "./useActionItems";

interface VariantDigestProps {
  items: readonly ActionItem[];
}

/** One scroll, every open item in order, each with its own dismiss. */
export function VariantDigest({ items: initial }: VariantDigestProps) {
  const { items, dismiss } = useActionItems(initial);
  return (
    <div className="mx-auto w-full max-w-md px-4 pb-16">
      <PageHeader
        title="Good morning"
        subtitle={
          items.length > 0
            ? `${countThings(items.length)} from your 8:02 message`
            : "Everything from your 8:02 message is handled"
        }
      />
      <div className="flex flex-col gap-8">
        <AnimatePresence initial={false} mode="popLayout">
          {items.map((item) => (
            <m.section
              key={item.id}
              layout
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.97 }}
              transition={{ duration: 0.2, ease: [0.23, 1, 0.32, 1] }}
            >
              <ItemTitleRow item={item} onDismiss={dismiss} />
              <ActionItemBody item={item} />
            </m.section>
          ))}
        </AnimatePresence>
        {items.length === 0 && <AllClear />}
      </div>
    </div>
  );
}

"use client";

import { Accordion } from "@heroui/react";
import { ActionItemBody } from "./ActionItemBody";
import type { ActionItem } from "./fixtures";
import { countThings } from "./itemMeta";
import { AllClear, ItemDismissButton, KindTile, PageHeader } from "./shared";
import { useActionItems } from "./useActionItems";

interface VariantTriageProps {
  items: readonly ActionItem[];
}

/** A compact list of one-line rows; a row opens into its full card. */
export function VariantTriage({ items: initial }: VariantTriageProps) {
  const { items, dismiss } = useActionItems(initial);
  return (
    <div className="mx-auto w-full max-w-md px-4 pb-16">
      <PageHeader
        title={items.length > 0 ? countThings(items.length) : "All clear"}
        subtitle="Open one to deal with it"
      />
      {items.length === 0 ? (
        <AllClear />
      ) : (
        <Accordion
          variant="default"
          defaultExpandedKeys={[items[0].id]}
          className="flex flex-col gap-2 bg-transparent"
        >
          {items.map((item) => (
            <Accordion.Item
              key={item.id}
              id={item.id}
              className="rounded-3xl bg-zinc-900"
            >
              <Accordion.Heading>
                <Accordion.Trigger className="gap-3 px-4 py-3.5">
                  <KindTile kind={item.kind} />
                  <span className="flex min-w-0 flex-1 flex-col items-start text-left">
                    <span className="max-w-full truncate text-sm font-medium text-zinc-100">
                      {item.title}
                    </span>
                    <span className="max-w-full truncate text-xs text-zinc-500">
                      {item.summary}
                    </span>
                  </span>
                  <Accordion.Indicator />
                </Accordion.Trigger>
              </Accordion.Heading>
              <Accordion.Panel>
                <div className="flex flex-col gap-2 px-2 pb-3">
                  <ActionItemBody item={item} />
                  <ItemDismissButton item={item} onDismiss={dismiss} />
                </div>
              </Accordion.Panel>
            </Accordion.Item>
          ))}
        </Accordion>
      )}
    </div>
  );
}

"use client";

import { Disclosure } from "@heroui/react";
import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";

/** A part of the panel that opens in place. Closed it is one quiet line; open, one filled block. */
export function Section({
  title,
  after,
  onOpen,
  children,
}: {
  title: string;
  /** What it says while closed, at the far end. */
  after?: ReactNode;
  onOpen?: () => void;
  children: ReactNode;
}) {
  return (
    <div className="-mx-2 rounded-xl transition-colors duration-200 has-data-[expanded=true]:bg-white/[0.04]">
      <Disclosure onExpandedChange={(isOpen) => isOpen && onOpen?.()}>
        <Disclosure.Heading>
          <GaiaButton
            slot="trigger"
            size="sm"
            variant="row"
            shape="md"
            tone="muted"
            hoverTone="bright"
            inset="tight"
            className="h-8 w-full min-w-0 justify-start gap-1 text-[13px] font-medium"
          >
            {title}
            <Disclosure.Indicator className="size-3.5" />
            {after && (
              <span className="ml-auto flex items-center gap-1.5">{after}</span>
            )}
          </GaiaButton>
        </Disclosure.Heading>
        <Disclosure.Content>
          <div className="px-2 pb-1.5">{children}</div>
        </Disclosure.Content>
      </Disclosure>
    </div>
  );
}

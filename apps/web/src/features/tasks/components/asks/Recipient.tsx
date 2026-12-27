"use client";

import { useState } from "react";

import { Press } from "@/components/card-kit/press";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/components/shared/Unfold";
import { Face } from "@/features/tasks/components/asks/Face";
import { cn } from "@/lib/utils";

/** Who a mail goes to, by name and face. The address opens on a press, and stands there by itself when it is not where they wrote from. */
export function Recipient({
  name,
  addresses,
  isTheirs,
}: {
  name: string;
  addresses: string[];
  /** It answers a mail from this very address. */
  isTheirs: boolean;
}) {
  const [isOpen, setIsOpen] = useState(!isTheirs);
  return (
    <span>
      <Press
        aria-expanded={isOpen}
        onPress={() => setIsOpen(!isOpen)}
        className="inline-flex max-w-full items-center gap-1.5 rounded-md text-left align-bottom"
      >
        <Face address={addresses[0]} size={20} />
        <span className="truncate" title={name}>
          {name}
        </span>
        <ChevronDown
          className={cn(
            "size-4 shrink-0 text-ink-muted transition-transform",
            isOpen && "rotate-180",
          )}
        />
      </Press>
      <Unfold isOpen={isOpen}>
        <span className="block text-ink-muted wrap-anywhere">
          {addresses.join(", ")}
        </span>
      </Unfold>
    </span>
  );
}

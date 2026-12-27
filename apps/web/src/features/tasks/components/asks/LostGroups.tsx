"use client";

import { Cancel01Icon } from "@icons";
import type { AskSentMail } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";

import { Press } from "@/components/card-kit/press";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/components/shared/Unfold";
import { byTrouble } from "@/features/tasks/model/actionModel";
import { cn } from "@/lib/utils";

/** Many mails that reached nobody, by why: each reason once, over who it kept from hearing. */
export function LostGroups({ mails }: { mails: AskSentMail[] }) {
  const [open, setOpen] = useState<string>();
  return byTrouble(mails).map(({ why, mails: same }) => {
    const isOpen = why === open;
    return (
      <li
        key={why}
        className={surfaceVariants({ pad: "none", className: "px-4" })}
      >
        <Press
          aria-expanded={isOpen}
          onPress={() => setOpen(isOpen ? undefined : why)}
          className="flex min-h-12 w-full items-center gap-3 rounded-md text-left"
        >
          <Cancel01Icon className="size-5 shrink-0 text-danger" />
          <span className="font-medium tabular-nums text-ink">
            {same.length}
          </span>
          <span className="min-w-0 flex-1 text-ink-body">{why}</span>
          <ChevronDown
            className={cn(
              "size-4 shrink-0 text-ink-muted transition-transform",
              isOpen && "rotate-180",
            )}
          />
        </Press>
        <Unfold isOpen={isOpen}>
          <ul className="space-y-1.5 pb-4 pl-8 text-sm leading-5">
            {same.map(({ id, name, to }) => (
              <li key={id} dir="auto" className="wrap-anywhere">
                <span className="mr-2 text-ink">{name ?? to}</span>
                {name && <span className="text-ink-muted">{to}</span>}
              </li>
            ))}
          </ul>
        </Unfold>
      </li>
    );
  });
}

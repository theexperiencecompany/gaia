"use client";

import { Tooltip } from "@heroui/react";
import type { AskFact } from "@shared/api/generated";
import { format, parseISO } from "date-fns";

/** Who said it and when, over their exact words. */
const sourceOf = ({ said_by, is_own, said_at }: AskFact) =>
  [
    is_own ? "You" : (said_by ?? "What GAIA knows about you"),
    said_at && format(parseISO(said_at), "MMM d"),
  ]
    .filter(Boolean)
    .join(", ");

/** A few words you can check: hover or focus them to read where they come from. */
export function FactMark({ text, fact }: { text: string; fact: AskFact }) {
  return (
    <Tooltip delay={150}>
      <Tooltip.Trigger
        className="underline decoration-line-strong underline-offset-4"
        render={(props) => <span {...props} />}
      >
        {text}
      </Tooltip.Trigger>
      <Tooltip.Content placement="top" className="max-w-80">
        <p className="text-xs text-ink-muted">{sourceOf(fact)}</p>
        <p dir="auto" className="mt-1 text-sm leading-5 text-ink">
          {fact.said}
        </p>
      </Tooltip.Content>
    </Tooltip>
  );
}

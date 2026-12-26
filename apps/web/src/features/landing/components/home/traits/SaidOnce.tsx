"use client";

import { CheckmarkCircle02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { useRef } from "react";
import { Appear } from "@/features/landing/components/home/Appear";
import { Swap } from "@/features/landing/components/home/Swap";
import {
  APART_MS,
  REST_MS,
} from "@/features/landing/components/home/traits/rhythm";
import { useExamples } from "@/features/landing/components/home/useExamples";

const ROUTINES = [
  {
    ask: "every friday, chase anyone who hasn't paid me",
    runs: [
      ["Friday 4", "3 chased"],
      ["Friday 11", "1 chased"],
      ["Friday 18", "All paid"],
    ],
  },
  {
    ask: "every monday, tell me what our rivals changed",
    runs: [
      ["Monday 7", "2 new prices"],
      ["Monday 14", "Nothing new"],
      ["Monday 21", "1 new shop"],
    ],
  },
  {
    ask: "on the 1st, put my receipts in order",
    runs: [
      ["1 April", "31 receipts"],
      ["1 May", "27 receipts"],
      ["1 June", "40 receipts"],
    ],
  },
] as const;

/** One sentence, then every time it happened by itself. */
export function SaidOnce() {
  const ref = useRef<HTMLDivElement>(null);
  const { example, index } = useExamples(ref, ROUTINES, {
    restMs: REST_MS,
    firstMs: APART_MS,
  });
  return (
    <div ref={ref} className="mt-auto p-5">
      <Swap of={index}>
        <Appear className="mb-4 flex justify-end pr-2">
          <p className="imessage-bubble imessage-from-me copy-lead">
            {example.ask}
          </p>
        </Appear>
        <ul
          className={surfaceVariants({
            size: "lg",
            pad: "none",
            className: "px-5 py-2",
          })}
        >
          {example.runs.map(([day, result], place) => (
            <li key={day}>
              <Appear turn={place + 1} className="flex h-12 items-center gap-3">
                <CheckmarkCircle02Icon className="size-6 text-success" />
                <span className="font-medium text-ink-strong">{day}</span>
                <span className="ml-auto text-ink-muted">{result}</span>
              </Appear>
            </li>
          ))}
        </ul>
      </Swap>
    </div>
  );
}

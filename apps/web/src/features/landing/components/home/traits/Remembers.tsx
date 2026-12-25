"use client";

import { useRef } from "react";
import { Appear } from "@/features/landing/components/home/Appear";
import { Swap } from "@/features/landing/components/home/Swap";
import {
  APART_MS,
  REST_MS,
} from "@/features/landing/components/home/traits/rhythm";
import { useExamples } from "@/features/landing/components/home/useExamples";

const MEMORIES = [
  {
    before: "January",
    said: "btw i'm allergic to peanuts",
    now: "June",
    used: "booked the thai place for saturday. i told them no peanuts",
  },
  {
    before: "March",
    said: "ugh, never again a flight before ten",
    now: "September",
    used: "found berlin for $140. it leaves at 11:20, i know how you feel about mornings",
  },
  {
    before: "May",
    said: "ana just moved to the design team",
    now: "August",
    used: "sent the new logo to ana, since design is hers now",
  },
] as const;
const DATE = "text-center text-sm text-ink-faint";

/** Something said in passing, still known months later. */
export function Remembers() {
  const ref = useRef<HTMLDivElement>(null);
  const { example, index } = useExamples(ref, MEMORIES, {
    restMs: REST_MS,
    firstMs: APART_MS * 2,
  });
  return (
    <div ref={ref} className="mt-auto px-7 pb-8 copy-lead">
      <Swap of={index} className="flex flex-col gap-3">
        <Appear className="flex flex-col gap-3">
          <p className={DATE}>{example.before}</p>
          <p className="imessage-bubble imessage-from-me">{example.said}</p>
        </Appear>
        <Appear turn={2} className="mt-6 flex flex-col gap-3">
          <p className={DATE}>{example.now}</p>
          <p className="imessage-bubble imessage-from-them max-w-[88%] text-ink-strong">
            {example.used}
          </p>
        </Appear>
      </Swap>
    </div>
  );
}

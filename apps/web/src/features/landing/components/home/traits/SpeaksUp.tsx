"use client";

import { surfaceVariants } from "@shared/cards/surface";
import Image from "next/image";
import { useRef } from "react";
import { Appear } from "@/features/landing/components/home/Appear";
import { Swap } from "@/features/landing/components/home/Swap";
import {
  APART_MS,
  REST_MS,
} from "@/features/landing/components/home/traits/rhythm";
import { useExamples } from "@/features/landing/components/home/useExamples";

const GAIA = "/images/landing/gaia-qr.webp";

/** One each of what the tile says: something clashes, runs late, runs out. */
const MOMENTS = [
  {
    seen: [
      ["Design review", "3:00 pm"],
      ["School pickup", "3:00 pm"],
    ],
    text: "design review clashes with school pickup. want me to move it to 4:30?",
  },
  {
    seen: [
      ["Flight to Lisbon", "6:00 pm"],
      ["Now leaves at", "7:10 pm"],
    ],
    text: "your flight's running late. want me to tell the driver?",
  },
  {
    seen: [
      ["Trip to Tokyo", "2 April"],
      ["Passport runs out", "14 March"],
    ],
    text: "your passport runs out before tokyo. there's a renewal slot on tuesday, want it?",
  },
] as const;

/** What GAIA noticed, and the text it sent about it. */
export function SpeaksUp() {
  const ref = useRef<HTMLDivElement>(null);
  const { example, index } = useExamples(ref, MOMENTS, {
    restMs: REST_MS,
    firstMs: APART_MS * 2,
  });
  return (
    <div ref={ref} className="mt-auto px-5 pb-5">
      <Swap of={index} className="flex flex-col gap-2">
        <Appear>
          <dl
            className={surfaceVariants({
              size: "lg",
              pad: "none",
              className: "px-5 py-2",
            })}
          >
            {example.seen.map(([what, when]) => (
              <div key={what} className="flex h-12 items-center">
                <dt className="font-medium text-ink-strong">{what}</dt>
                <dd className="ml-auto text-ink-muted tabular-nums">{when}</dd>
              </div>
            ))}
          </dl>
        </Appear>
        <Appear turn={2} className="mt-3 flex items-end gap-2.5 pr-3 copy-lead">
          <Image
            src={GAIA}
            alt=""
            width={96}
            height={96}
            className="size-9 shrink-0"
          />
          <p className="imessage-bubble imessage-from-them text-ink-strong">
            {example.text}
          </p>
        </Appear>
      </Swap>
    </div>
  );
}

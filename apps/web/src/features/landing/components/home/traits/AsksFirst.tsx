"use client";

import { CheckmarkCircle02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { useEffect, useRef, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { Appear } from "@/features/landing/components/home/Appear";
import { Swap } from "@/features/landing/components/home/Swap";
import { REST_MS } from "@/features/landing/components/home/traits/rhythm";
import { useExamples } from "@/features/landing/components/home/useExamples";

const REQUESTS = [
  {
    where: "To Sam at Harbor",
    what: "Invoice 118",
    text: "Hi Sam, a quick nudge on the $2,400. When can I expect it?",
    no: "Change it",
    yes: "Send it",
    done: "Sent",
  },
  {
    where: "Thursday to Sunday",
    what: "Flights to Lisbon",
    text: "Window seat, out at 9:40, home on Sunday evening. $214 in all.",
    no: "Other times",
    yes: "Book it",
    done: "Booked",
  },
  {
    where: "Tomorrow at nine",
    what: "The opening post",
    text: "Doors open on Monday. The first coffee is on us. Come and say hi.",
    no: "Change it",
    yes: "Post it",
    done: "Scheduled",
  },
] as const;
const SAID_YES_MS = 1600;

/** Something that goes nowhere until you say so; try it. */
export function AsksFirst() {
  const ref = useRef<HTMLDivElement>(null);
  const { example, index, next, hold } = useExamples(ref, REQUESTS, {
    restMs: REST_MS,
  });
  /** The request you said yes to. */
  const [agreed, setAgreed] = useState<number | null>(null);
  const isAgreed = agreed === index;
  // next is new on every render, and the wait must not restart with it
  useEffect(() => {
    if (!isAgreed) return;
    const timer = setTimeout(() => {
      setAgreed(null);
      next();
    }, SAID_YES_MS);
    return () => clearTimeout(timer);
  }, [isAgreed]);

  return (
    <div ref={ref} className="mt-auto p-5" {...hold}>
      <Swap of={index}>
        <Appear
          className={surfaceVariants({
            size: "lg",
            pad: "none",
            className: "p-5",
          })}
        >
          <p className="text-sm text-ink-muted">{example.where}</p>
          <p className="mt-1 text-lg font-semibold text-ink-strong">
            {example.what}
          </p>
          <p className="mt-2 leading-relaxed text-ink-body">{example.text}</p>
          <div className="mt-5 flex h-12 items-center gap-2">
            {isAgreed ? (
              <p className="flex animate-in items-center gap-2 font-medium text-success duration-300 fade-in zoom-in-95 motion-reduce:animate-none">
                <CheckmarkCircle02Icon className="size-6" />
                {example.done}
              </p>
            ) : (
              <>
                <GaiaButton
                  fullWidth
                  size="lg"
                  variant="default-soft"
                  onPress={next}
                >
                  {example.no}
                </GaiaButton>
                <GaiaButton
                  fullWidth
                  size="lg"
                  onPress={() => setAgreed(index)}
                >
                  {example.yes}
                </GaiaButton>
              </>
            )}
          </div>
        </Appear>
      </Swap>
    </div>
  );
}

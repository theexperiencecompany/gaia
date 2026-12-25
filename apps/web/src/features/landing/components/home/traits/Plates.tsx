"use client";

import { CheckmarkCircle02Icon } from "@icons";
import NumberFlow from "@number-flow/react";
import { surfaceVariants } from "@shared/cards/surface";
import { useRef } from "react";
import { Swap } from "@/features/landing/components/home/Swap";
import { useExamples } from "@/features/landing/components/home/useExamples";
import { cn } from "@/lib/utils";

interface Job {
  what: string;
  /** What GAIA has to show for it; missing on the one thing only you can do. */
  result?: string;
}

/** Three of somebody's lists, each with the one thing on it that is theirs. */
const LISTS: readonly (readonly Job[])[] = [
  [
    { what: "Chase the $2,400", result: "Paid" },
    { what: "Slides for Monday", result: "12 ready" },
    { what: "Plan mum's visit", result: "Booked" },
    { what: "Sign the lease" },
  ],
  [
    { what: "Compare the three offers", result: "Done" },
    { what: "Find a room for 40", result: "Held" },
    { what: "Answer Priya's questions", result: "Sent" },
    { what: "Pick the paint" },
  ],
  [
    { what: "Trip onto expenses", result: "Filed" },
    { what: "Read up on Lisbon rents", result: "2 pages" },
    { what: "Everyone's shirt sizes", result: "All 14" },
    { what: "Call your sister" },
  ],
];
const HANDED_OVER = 3;

function Plate({
  name,
  count,
  isGaias = false,
}: Readonly<{ name: string; count: number; isGaias?: boolean }>) {
  return (
    <p className={cn("text-ink-muted", isGaias && "text-right")}>
      <NumberFlow
        value={count}
        className={cn(
          "block text-6xl font-semibold tracking-[-0.04em]",
          isGaias ? "text-accent" : "text-ink-strong",
        )}
      />
      {name}
    </p>
  );
}

/** A to-do list getting done: one job after another is GAIA's, until only yours is left. */
export function Plates() {
  const ref = useRef<HTMLDivElement>(null);
  const {
    example: jobs,
    index,
    step: handed,
  } = useExamples(ref, LISTS, {
    steps: HANDED_OVER,
    stepMs: 1050,
    restMs: 3200,
  });

  return (
    <div ref={ref} className="mt-auto p-5">
      <div className="flex justify-between px-4 pb-5">
        <Plate name="on your plate" count={jobs.length - handed} />
        <Plate name="on GAIA's" count={handed} isGaias />
      </div>
      <Swap
        of={index}
        className={surfaceVariants({
          size: "lg",
          pad: "none",
          className: "px-5 py-2",
        })}
      >
        <ul>
          {jobs.map(({ what, result }, place) => {
            const isDone = place < handed;
            return (
              <li key={what} className="flex h-12 items-center gap-3">
                <span className="relative size-6 shrink-0">
                  <span
                    className={cn(
                      "absolute inset-0.5 rounded-full border-2 border-line-strong transition-opacity duration-300",
                      isDone && "opacity-0",
                    )}
                  />
                  <CheckmarkCircle02Icon
                    className={cn(
                      "size-6 text-success transition-[scale,opacity] duration-300 ease-out",
                      !isDone && "scale-50 opacity-0",
                    )}
                  />
                </span>
                <span className="truncate text-ink">{what}</span>
                <span
                  className={cn(
                    "ml-auto shrink-0 text-ink-muted transition-opacity duration-300",
                    !isDone && "opacity-0",
                  )}
                >
                  {result}
                </span>
              </li>
            );
          })}
        </ul>
      </Swap>
    </div>
  );
}

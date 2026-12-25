"use client";

import { CheckmarkCircle02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { Appear } from "@/features/landing/components/home/Appear";
import { Swap } from "@/features/landing/components/home/Swap";
import { useExamples } from "@/features/landing/components/home/useExamples";

const GAIA = "/images/landing/gaia-qr.webp";
/** The tiles take their turns: the same rhythm, started one after the other. */
const REST_MS = 4600;
const APART_MS = 1500;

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
        <Appear
          turn={2}
          className="mt-3 flex items-end gap-2.5 pr-3 text-[17px]"
        >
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
          <p className="imessage-bubble imessage-from-me text-[17px]">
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
    <div ref={ref} className="mt-auto px-7 pb-8 text-[17px]">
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

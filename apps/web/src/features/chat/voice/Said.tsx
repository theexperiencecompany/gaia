"use client";

import { type CSSProperties, useLayoutEffect, useRef } from "react";
import { cn } from "@/lib/utils";
import styles from "./voice.module.css";

const SETTLE = "cubic-bezier(0.32, 0.72, 0, 1)";
const RESIZE_MS = 480;
/** A word that has to go to another line comes up there; it never crosses the others. */
const REAPPEAR = {
  duration: 320,
  // The words that stay have made most of the room by now.
  delay: 160,
  easing: "ease-out",
  fill: "backwards",
} as const;
/** This many of the newest words stay bright; what came before steps back. */
const FRESH = 24;
/** The line height of .words. */
const LEADING = 1.3;

/** The sizes the words come in, in pixels, each up to so many letters. Between two of them nothing moves. */
export type Letters = readonly (readonly [size: number, upTo: number])[];

const sizeFor = (length: number, letters: Letters): number =>
  (letters.find(([, upTo]) => length <= upTo) ??
    letters[letters.length - 1])[0];

interface Place {
  x: number;
  y: number;
  /** Which line it is on. */
  line: number;
  size: number;
}

/** Where every word lies in the paragraph. */
function placesOf(words: readonly HTMLElement[], size: number): Place[] {
  const top = words[0]?.offsetTop ?? 0;
  return words.map(({ offsetLeft, offsetTop }) => ({
    x: offsetLeft,
    y: offsetTop - top,
    line: Math.round((offsetTop - top) / (size * LEADING)),
    size,
  }));
}

interface SaidProps {
  text: string;
  letters: Letters;
  className?: string;
}

/**
 * What you say, as you say it. The words lie still while they come; once there are too many for their size,
 * all of them ease down to the next one together.
 */
export function Said({ text, letters, className }: Readonly<SaidProps>) {
  const ref = useRef<HTMLParagraphElement>(null);
  const places = useRef<Place[]>([]);
  const size = sizeFor(text.length, letters);
  const words = text ? text.split(" ") : [];

  useLayoutEffect(() => {
    const shown = [...(ref.current?.children ?? [])] as HTMLElement[];
    const before = places.current;
    places.current = placesOf(shown, size);
    const isResized = before.length > 0 && before[0].size !== size;
    if (!isResized) return;
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    for (const [at, was] of before.entries()) {
      const now = places.current[at];
      if (!now) continue;
      if (was.line === now.line)
        shown[at].animate(
          {
            translate: [`${was.x - now.x}px ${was.y - now.y}px`, "0px 0px"],
            scale: [String(was.size / now.size), "1"],
          },
          { duration: RESIZE_MS, easing: SETTLE },
        );
      else
        shown[at].animate(
          { opacity: [0, 1], filter: ["blur(4px)", "blur(0px)"] },
          REAPPEAR,
        );
    }
  }, [size, text]);

  return (
    <p
      ref={ref}
      data-voice-words
      className={cn(styles.words, className)}
      style={{ "--letters": `${size}px` } as CSSProperties}
    >
      {words.map((word, at) => (
        <span
          // biome-ignore lint/suspicious/noArrayIndexKey: a word is where it was said
          key={at}
          className={styles.word}
          data-old={words.length - at > FRESH || undefined}
        >
          {`${word} `}
        </span>
      ))}
    </p>
  );
}

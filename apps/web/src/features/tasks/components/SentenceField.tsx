"use client";

import { TextArea } from "@heroui/react";
import { toneVariants } from "@shared/cards/tone";
import { inputVariants } from "@/components/shared/controlVariants";
import type { Mark, MarkKind } from "@/features/tasks/model/sentenceModel";
import { cn } from "@/lib/utils";

/** Each kind of word in the colour of the row it fills: when is cyan, apps violet, the rest amber or zinc. */
const MARK_TINT: Record<MarkKind, string> = {
  when: "bg-tag-blue-soft",
  app: "bg-tag-violet-soft",
  who: "bg-control",
  priority: "bg-tag-yellow-soft",
  delivery: "bg-control",
};

/** Same box, font and wrapping for the text and the tint behind it, so every mark sits under its word. */
const TYPE = "text-xl leading-7 font-medium whitespace-pre-wrap break-words";

/** The sentence with its marked spans wrapped; the text itself is invisible, only the tints show. */
function Tints({ text, marks }: { text: string; marks: Mark[] }) {
  const sorted = [...marks].sort((a, b) => a.start - b.start);
  const pieces: { at: number; text: string; kind?: MarkKind }[] = [];
  let at = 0;
  for (const mark of sorted) {
    if (mark.start < at) continue;
    pieces.push({ at, text: text.slice(at, mark.start) });
    pieces.push({
      at: mark.start,
      text: text.slice(mark.start, mark.end),
      kind: mark.kind,
    });
    at = mark.end;
  }
  pieces.push({ at, text: text.slice(at) });
  return (
    <div
      aria-hidden
      className={cn(
        "pointer-events-none absolute inset-0 text-transparent",
        TYPE,
      )}
    >
      {pieces.map((piece) =>
        piece.kind ? (
          <mark
            key={`mark-${piece.at}`}
            className={cn(
              "-mx-0.5 rounded-md px-0.5 text-transparent",
              MARK_TINT[piece.kind],
            )}
          >
            {piece.text}
          </mark>
        ) : (
          <span key={`plain-${piece.at}`}>{piece.text}</span>
        ),
      )}
    </div>
  );
}

/**
 * The new task's one sentence, with the words GAIA read tinted behind them as you
 * type, the way Linear marks a parsed date. Enter saves; the box grows with the text.
 */
export function SentenceField({
  value,
  marks,
  onChange,
  onSubmit,
}: {
  value: string;
  marks: Mark[];
  onChange: (value: string) => void;
  onSubmit: () => void;
}) {
  return (
    <div className="relative">
      <Tints text={value} marks={marks} />
      <TextArea
        autoFocus
        rows={1}
        aria-label="What needs doing"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== "Enter") return;
          event.preventDefault();
          onSubmit();
        }}
        placeholder="What needs doing?"
        className={inputVariants({
          variant: "inline",
          placeholder: "faint",
          className: toneVariants({
            tone: "ink",
            className: cn(
              "relative field-sizing-content block w-full resize-none",
              TYPE,
            ),
          }),
        })}
      />
    </div>
  );
}

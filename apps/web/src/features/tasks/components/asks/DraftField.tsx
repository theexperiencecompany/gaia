"use client";

import { TextArea } from "@heroui/react";

import { surfaceVariants } from "@shared/cards/surface";

import { inputVariants } from "@/components/shared/controlVariants";

/** The text itself, to change where it stands. */
export function DraftField({
  words,
  onChange,
  onDone,
}: {
  words: string;
  onChange: (words: string) => void;
  onDone: () => void;
}) {
  return (
    // As wide as the text it stands for, so no line breaks elsewhere while you write.
    <div
      className={surfaceVariants({
        tone: "inset",
        size: "sm",
        pad: "none",
        className: "-mx-3 px-3 py-2",
      })}
    >
      <TextArea
        autoFocus
        fullWidth
        aria-label="The text"
        value={words}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => event.key === "Escape" && onDone()}
        className={inputVariants({
          variant: "inline",
          className:
            "field-sizing-content max-h-[50vh] resize-none text-[length:inherit] leading-6",
        })}
      />
    </div>
  );
}

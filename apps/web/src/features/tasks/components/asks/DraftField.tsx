"use client";

import { TextArea } from "@heroui/react";

import { inputVariants } from "@/components/shared/controlVariants";

/** The mail itself, to change where it stands. */
export function DraftField({
  words,
  onChange,
}: {
  words: string;
  onChange: (words: string) => void;
}) {
  return (
    <TextArea
      autoFocus
      fullWidth
      aria-label="Your mail"
      value={words}
      onChange={(event) => onChange(event.target.value)}
      className={inputVariants({
        variant: "inline",
        className:
          "field-sizing-content max-h-[50vh] resize-none text-[length:inherit] leading-6",
      })}
    />
  );
}

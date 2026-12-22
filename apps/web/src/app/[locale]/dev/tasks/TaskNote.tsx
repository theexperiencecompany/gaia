"use client";

import { TextArea } from "@heroui/react";
import { useLayoutEffect, useRef, useState } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { toneVariants } from "@/components/shared/tone";
import { cn } from "@/lib/utils";

/** Lines a note shows before the rest folds away; the folded height below is the same number. */
const FOLDED_LINES = 8;

/** The body under a task's name. A long one folds so the properties stay in view, and opens to be edited. */
export default function TaskNote({
  label,
  placeholder,
  value,
  onChange,
}: {
  label: string;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const field = useRef<HTMLTextAreaElement>(null);
  const [isOpen, setIsOpen] = useState(false);
  const [isLong, setIsLong] = useState(false);
  useLayoutEffect(() => {
    const el = field.current;
    if (!el) return;
    const line = Number.parseFloat(getComputedStyle(el).lineHeight);
    setIsLong(el.scrollHeight > line * (FOLDED_LINES + 0.5));
  }, [value]);
  const isFolded = isLong && !isOpen;

  return (
    <div>
      <TextArea
        ref={field}
        aria-label={label}
        dir="auto"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onFocus={() => setIsOpen(true)}
        placeholder={placeholder}
        rows={1}
        className={inputVariants({
          variant: "inline",
          placeholder: "subtle",
          className: toneVariants({
            tone: "faint",
            className: cn(
              "field-sizing-content block w-full resize-none text-sm leading-relaxed",
              isFolded && "max-h-[8lh] overflow-hidden",
            ),
          }),
        })}
      />
      {isLong && (
        <GaiaButton
          size="sm"
          variant="text"
          inset="none"
          tone="muted"
          hoverTone="bright"
          aria-expanded={isOpen}
          onPress={() => setIsOpen(!isOpen)}
          className="h-7 min-w-0 text-[13px]"
        >
          {isOpen ? "Show less" : "Show more"}
        </GaiaButton>
      )}
    </div>
  );
}

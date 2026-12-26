"use client";

import { Input } from "@heroui/react";

import { inputVariants } from "@/components/shared/controlVariants";
import { useStoredText } from "@/features/tasks/dev/flows/useStoredText";

/** What is wrong with a moment, in the founder's words; kept here and in the notes file on the test machine. */
export function MomentNote({ id }: { id: string }) {
  const { text, setText, save, state } = useStoredText(id);
  return (
    <div className="space-y-1 select-text">
      <Input
        fullWidth
        aria-label="What's off here?"
        placeholder="What's off here?"
        value={text}
        onChange={(event) => setText(event.target.value)}
        onBlur={() => void save()}
        onKeyDown={(event) => {
          if (event.key === "Enter") event.currentTarget.blur();
        }}
        className={inputVariants({
          variant: "sunken",
          className: "h-11 text-base text-warning",
        })}
      />
      {state && <p className="px-1 text-sm text-ink-muted">{state}</p>}
    </div>
  );
}

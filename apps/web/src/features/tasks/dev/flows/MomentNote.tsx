"use client";

import { Input } from "@heroui/react";
import { useState } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { useFlowNotes } from "@/features/tasks/dev/flows/flowNotes";

/** What is wrong here, in the founder's words. */
export function MomentNote({
  id,
  label = "What's off here?",
}: {
  id: string;
  label?: string;
}) {
  const saved = useFlowNotes(({ notes }) => notes[id] ?? "");
  const write = useFlowNotes((state) => state.write);
  const [text, setText] = useState(saved);
  const [state, setState] = useState<string>();
  const save = async () => {
    if (text.trim() === saved) return;
    const isSent = await write(id, text.trim());
    setState(isSent ? "Saved" : "Only saved in this browser");
  };
  return (
    <div className="space-y-1 select-text">
      <Input
        fullWidth
        aria-label={label}
        placeholder={label}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onBlur={() => void save()}
        onKeyDown={(event) => {
          if (event.key === "Enter") event.currentTarget.blur();
        }}
        className={inputVariants({
          variant: "sunken",
          className: "h-11 text-base",
        })}
      />
      {state && <p className="px-1 text-sm text-ink-muted">{state}</p>}
    </div>
  );
}

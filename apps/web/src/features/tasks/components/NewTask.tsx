"use client";

import { Input } from "@heroui/react";
import type { TaskCreateRequest } from "@shared/api/generated";
import { toneVariants } from "@shared/cards/tone";
import { useRef, useState } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import { WhenChip } from "@/features/tasks/components/WhenChip";
import { useFocusAfterMenu } from "@/features/tasks/hooks/useFocusAfterMenu";
import { readTodo, requestFrom } from "@/features/tasks/model/newTaskModel";

/** A to-do being typed, in the list where it will live. A date you write shows as the chip it becomes. */
export function NewTodoRow({
  onCreate,
  onDone,
}: {
  onCreate: (request: TaskCreateRequest) => void;
  onDone: () => void;
}) {
  const [title, setTitle] = useState("");
  const input = useRef<HTMLInputElement>(null);
  useFocusAfterMenu(input);
  const commit = () => {
    if (title.trim()) onCreate(requestFrom(readTodo(title)));
    setTitle("");
  };

  return (
    <div className="flex gap-3 rounded-xl bg-white/[0.04] px-2 py-2">
      <span className="flex size-7 shrink-0 -translate-y-0.5 items-center justify-center">
        <span className="size-5 rounded-full border-2 border-dashed border-zinc-600" />
      </span>
      <Input
        ref={input}
        aria-label="New to-do"
        value={title}
        onChange={(event) => setTitle(event.target.value)}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing) return;
          if (event.key === "Enter") commit();
          if (event.key === "Escape") onDone();
        }}
        onBlur={() => {
          // Losing focus before the row ever had it is the opening button, not the user leaving.
          if (document.activeElement === input.current) return;
          commit();
          onDone();
        }}
        placeholder="What do you need to do?"
        className={inputVariants({
          variant: "inline",
          placeholder: "faint",
          className: toneVariants({
            tone: "strong",
            className: "h-7 min-w-0 flex-1 text-sm",
          }),
        })}
      />
      <span className="flex h-7 shrink-0 items-center empty:hidden">
        <WhenChip when={readTodo(title).when} />
      </span>
    </div>
  );
}

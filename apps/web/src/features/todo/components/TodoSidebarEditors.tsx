"use client";

import { Input, TextArea } from "@heroui/react";
import { toneVariants } from "@shared/cards/tone";
import { useState } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import type { Priority } from "@/types/features/todoTypes";
import { TodoCheckbox } from "./shared/TodoCheckbox";

interface TodoSidebarTitleProps {
  title: string;
  completed: boolean;
  priority: Priority;
  onToggleComplete: () => void;
  onSave: (title: string) => void;
}

export function TodoSidebarTitle({
  title,
  completed,
  priority,
  onToggleComplete,
  onSave,
}: Readonly<TodoSidebarTitleProps>) {
  const [isEditing, setIsEditing] = useState(false);
  const save = (value: string) => {
    onSave(value);
    setIsEditing(false);
  };

  return (
    <div className="flex items-start gap-2">
      <TodoCheckbox
        label={`Mark ${title} complete`}
        completed={completed}
        priority={priority}
        onChange={onToggleComplete}
        size="lg"
        className="mt-0.75"
      />
      <div className="flex-1 space-y-3">
        {isEditing ? (
          <Input
            defaultValue={title}
            onKeyDown={(e) => {
              // Don't commit while an IME composition is active (CJK
              // users press Enter to confirm candidates).
              if (e.nativeEvent.isComposing) return;
              if (e.key === "Enter") {
                save(e.currentTarget.value);
              }
              if (e.key === "Escape") {
                setIsEditing(false);
              }
            }}
            onBlur={(e) => save(e.target.value)}
            autoFocus
            className={inputVariants({
              variant: "transparent",
              placeholder: "faint",
              className: toneVariants({
                tone: "strong",
                className: "border-0 text-2xl font-medium shadow-none",
              }),
            })}
          />
        ) : (
          <h1
            className={`wrap-anywhere text-2xl leading-tight font-medium ${completed ? "text-zinc-500 line-through" : "text-zinc-100"}`}
          >
            <button
              type="button"
              onClick={() => setIsEditing(true)}
              className="w-full cursor-pointer text-left transition-colors hover:text-zinc-200"
            >
              {title}
            </button>
          </h1>
        )}
      </div>
    </div>
  );
}

interface TodoSidebarDescriptionProps {
  description: string | null | undefined;
  completed: boolean;
  onSave: (description: string) => void;
}

export function TodoSidebarDescription({
  description,
  completed,
  onSave,
}: Readonly<TodoSidebarDescriptionProps>) {
  const [isEditing, setIsEditing] = useState(false);

  if (isEditing) {
    return (
      <TextArea
        defaultValue={description || ""}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            setIsEditing(false);
          }
        }}
        onBlur={(e) => {
          onSave(e.target.value);
          setIsEditing(false);
        }}
        placeholder="Add a description..."
        rows={4}
        autoFocus
        className={inputVariants({
          variant: "subtle",
          placeholder: "faint",
          className: toneVariants({
            tone: "bright",
            className: "max-h-40 shadow-none",
          }),
        })}
      />
    );
  }

  return (
    <p
      className={`text-sm leading-relaxed ${completed ? "text-zinc-600" : "text-zinc-400"}`}
    >
      <button
        type="button"
        onClick={() => setIsEditing(true)}
        className="w-full cursor-pointer text-left transition-colors hover:text-zinc-300"
      >
        {description || "Add a description..."}
      </button>
    </p>
  );
}

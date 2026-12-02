"use client";

import { Checkbox } from "@heroui/react";
import { checkboxVariants } from "@/components/shared/controlVariants";
import { shapeVariants } from "@/components/shared/shape";
import { Priority } from "@/types/features/todoTypes";

const PRIORITY_RINGS = {
  [Priority.HIGH]: "danger",
  [Priority.MEDIUM]: "warning",
  [Priority.LOW]: "accent",
  [Priority.NONE]: "muted",
} as const;

interface TodoCheckboxProps {
  completed: boolean;
  priority: Priority;
  onChange: (completed: boolean) => void;
  /** md beside a list row's title, lg beside the sidebar's heading. */
  size: "md" | "lg";
  className?: string;
}

/** A todo's round completion control: a dashed ring in its priority colour until it is done. */
export function TodoCheckbox({
  completed,
  priority,
  onChange,
  size,
  className,
}: TodoCheckboxProps) {
  return (
    <Checkbox
      aria-label={completed ? "Mark as not done" : "Mark as done"}
      className={shapeVariants({
        shape: "pill",
        className: checkboxVariants({
          size,
          ring: PRIORITY_RINGS[priority],
          className,
        }),
      })}
      isSelected={completed}
      onChange={onChange}
    >
      <Checkbox.Content>
        <Checkbox.Control>
          <Checkbox.Indicator />
        </Checkbox.Control>
      </Checkbox.Content>
    </Checkbox>
  );
}

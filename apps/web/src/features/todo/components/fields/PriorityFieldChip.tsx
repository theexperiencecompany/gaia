"use client";

import { Flag02Icon } from "@icons";
import { Priority } from "@/types/features/todoTypes";

import BaseFieldChip from "./BaseFieldChip";
import FieldChipOption from "./FieldChipOption";

interface PriorityFieldChipProps {
  value?: Priority;
  onChange: (priority: Priority) => void;
  className?: string;
}

const priorityOptions = [
  {
    value: Priority.NONE,
    label: "None",
    color: "default" as const,
    shortcut: null,
    flagClass: "text-zinc-500",
  },
  {
    value: Priority.LOW,
    label: "Low",
    color: "primary" as const,
    shortcut: "P3",
    flagClass: "text-blue-400",
  },
  {
    value: Priority.MEDIUM,
    label: "Medium",
    color: "warning" as const,
    shortcut: "P2",
    flagClass: "text-yellow-400",
  },
  {
    value: Priority.HIGH,
    label: "High",
    color: "danger" as const,
    shortcut: "P1",
    flagClass: "text-red-400",
  },
];

export default function PriorityFieldChip({
  value = Priority.NONE,
  onChange,
  className,
}: Readonly<PriorityFieldChipProps>) {
  const selectedOption = priorityOptions.find(
    (option) => option.value === value,
  );
  const displayValue =
    value === Priority.NONE ? undefined : selectedOption?.label;
  const variant = selectedOption?.color || "default";

  return (
    <BaseFieldChip
      label="Priority"
      value={displayValue}
      placeholder="Priority"
      icon={<Flag02Icon width={18} height={18} />}
      variant={variant}
      className={className}
    >
      {({ onClose }) => (
        <div className="p-1">
          {priorityOptions.map((option) => {
            return (
              <FieldChipOption
                key={option.value}
                onSelect={() => {
                  onChange(option.value);
                  onClose();
                }}
                className="justify-between rounded-md text-zinc-300"
              >
                <div className="flex items-center gap-2">
                  <Flag02Icon
                    width={20}
                    height={20}
                    className={option.flagClass}
                  />
                  <span>{option.label}</span>
                </div>
                {option.shortcut && (
                  <span className="font-mono text-xs text-zinc-500">
                    {option.shortcut}
                  </span>
                )}
              </FieldChipOption>
            );
          })}

          {/* Hint */}
          <div className="mt-1 px-3 py-2">
            <p className="text-xs text-zinc-500">
              Type{" "}
              <span className="rounded bg-zinc-800 px-1 font-mono">p1</span>,{" "}
              <span className="rounded bg-zinc-800 px-1 font-mono">p2</span>, or{" "}
              <span className="rounded bg-zinc-800 px-1 font-mono">p3</span> in
              title/description
            </p>
          </div>
        </div>
      )}
    </BaseFieldChip>
  );
}

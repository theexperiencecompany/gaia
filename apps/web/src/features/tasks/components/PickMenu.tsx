"use client";

import { Dropdown } from "@heroui/react";
import { Tick02Icon } from "@icons";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { shapeVariants } from "@/components/shared/shape";

/**
 * A choice from a short list, as a 36px editor control that opens a menu. Picking
 * toggles an option; one that takes several keeps the menu open.
 */
export default function PickMenu({
  label,
  summary,
  isPlaceholder = false,
  options,
  selected,
  isMultiple,
  onPick,
}: {
  label: string;
  summary: string;
  isPlaceholder?: boolean;
  options: { id: string; label: string }[];
  selected: string[];
  isMultiple: boolean;
  onPick: (id: string) => void;
}) {
  const chosen = new Set(selected);
  return (
    <Dropdown>
      <GaiaButton
        size="sm"
        variant="sunken"
        shape="md"
        tone={isPlaceholder ? "muted" : "strong"}
        aria-label={label}
        className="h-9 w-52 min-w-0 justify-between gap-2 text-sm"
      >
        <span className="truncate">{summary}</span>
        <ChevronDown className="size-4 shrink-0 text-ink-faint" />
      </GaiaButton>
      <Dropdown.Popover
        placement="bottom end"
        offset={6}
        className={shapeVariants({ shape: "lg", className: "min-w-44" })}
      >
        <Dropdown.Menu
          aria-label={label}
          shouldCloseOnSelect={!isMultiple}
          onAction={(key) => onPick(String(key))}
        >
          {options.map((option) => (
            <Dropdown.Item
              key={option.id}
              id={option.id}
              textValue={option.label}
              className="gap-2"
            >
              {option.label}
              {chosen.has(option.id) && (
                <Tick02Icon className="ml-auto size-4 text-ink-muted" />
              )}
            </Dropdown.Item>
          ))}
        </Dropdown.Menu>
      </Dropdown.Popover>
    </Dropdown>
  );
}

"use client";

import { Popover } from "@heroui/react";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { cn } from "@/lib/utils";

interface BaseFieldChipProps {
  label: string;
  value?: string | React.ReactElement;
  placeholder: string;
  icon?: React.ReactElement;
  variant?:
    | "default"
    | "primary"
    | "secondary"
    | "success"
    | "warning"
    | "danger";
  onOpenChange?: (isOpen: boolean) => void;
  children:
    | React.ReactNode
    | ((props: { onClose: () => void }) => React.ReactNode);
  className?: string;
}

type FieldChipVariant = NonNullable<BaseFieldChipProps["variant"]>;

const VALUE_CLASS: Record<FieldChipVariant, string> = {
  default: "",
  secondary: "",
  primary: "bg-tag-blue-soft text-tag-blue",
  success: "bg-success-soft text-success",
  warning: "bg-warning-soft text-warning",
  danger: "bg-danger-soft text-danger",
};

export default function BaseFieldChip({
  label,
  value,
  placeholder,
  icon,
  variant = "default",
  onOpenChange,
  children,
  className,
}: BaseFieldChipProps) {
  const [isOpen, setIsOpen] = useState(false);

  const hasValue = value !== undefined && value !== null && value !== "";

  const valueClass = hasValue ? VALUE_CLASS[variant] : "";

  return (
    <Popover
      isOpen={isOpen}
      onOpenChange={(open) => {
        setIsOpen(open);
        onOpenChange?.(open);
      }}
    >
      <GaiaButton
        variant="tertiary"
        tone={hasValue ? "ink" : "faint"}
        hoverTone={hasValue ? "none" : "muted"}
        size="sm"
        aria-label={`${label} selection. Current value: ${hasValue ? (typeof value === "string" ? value : "selected") : "none selected"}`}
        className={cn(
          "h-8 min-w-0 gap-1 font-normal transition-all",
          valueClass,
          className,
        )}
      >
        {icon}
        <span className="max-w-30 truncate">
          {hasValue ? (
            value
          ) : (
            <span className="text-ink-muted">{placeholder}</span>
          )}
        </span>
        <ChevronDown
          width={14}
          height={14}
          className={cn("transition-transform", isOpen && "rotate-180")}
        />
      </GaiaButton>
      <Popover.Content
        placement="bottom start"
        className="min-w-68 max-w-68 shadow-floating"
      >
        <Popover.Arrow />
        <div className="flex w-full justify-start pl-4 pt-3 text-xs font-medium text-ink-muted">
          {label}
        </div>
        <div className="w-full">
          {typeof children === "function"
            ? children({ onClose: () => setIsOpen(false) })
            : children}
        </div>
      </Popover.Content>
    </Popover>
  );
}

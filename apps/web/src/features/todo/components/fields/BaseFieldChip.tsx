"use client";

import { Popover } from "@heroui/react";
import { useState } from "react";
import {
  GaiaButton,
  type GaiaButtonVariant,
} from "@/components/shared/GaiaButton";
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
}

type FieldChipVariant = NonNullable<BaseFieldChipProps["variant"]>;

const VALUE_VARIANT = {
  default: "tertiary",
  secondary: "tertiary",
  primary: "accent-soft",
  success: "success-soft",
  warning: "warning-soft",
  danger: "danger-soft",
} as const satisfies Record<FieldChipVariant, GaiaButtonVariant>;

export default function BaseFieldChip({
  label,
  value,
  placeholder,
  icon,
  variant = "default",
  onOpenChange,
  children,
}: Readonly<BaseFieldChipProps>) {
  const [isOpen, setIsOpen] = useState(false);

  const hasValue = value !== undefined && value !== null && value !== "";

  let valueLabel = "none selected";
  if (hasValue) valueLabel = typeof value === "string" ? value : "selected";

  return (
    <Popover
      isOpen={isOpen}
      onOpenChange={(open) => {
        setIsOpen(open);
        onOpenChange?.(open);
      }}
    >
      <GaiaButton
        variant={hasValue ? VALUE_VARIANT[variant] : "tertiary"}
        tone={hasValue ? "default" : "faint"}
        hoverTone={hasValue ? "none" : "muted"}
        size="sm"
        aria-label={`${label} selection. Current value: ${valueLabel}`}
        className="h-8 min-w-0 gap-1 font-normal transition-colors"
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
      <Popover.Content placement="bottom start" className="min-w-68 max-w-68">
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

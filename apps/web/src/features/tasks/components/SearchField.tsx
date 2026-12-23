"use client";

import { InputGroup } from "@heroui/react";
import { Cancel01Icon, Search01Icon } from "@icons";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { toneVariants } from "@/components/shared/tone";
import { cn } from "@/lib/utils";

/** A 36px search box; Escape or the clear button empties it. */
export function SearchField({
  value,
  onChange,
  placeholder,
  className,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  className?: string;
}) {
  return (
    <InputGroup
      className={inputVariants({
        variant: "sunken",
        className: cn("min-w-0", className),
      })}
    >
      <InputGroup.Prefix>
        <Search01Icon className="size-4 shrink-0 text-zinc-500" />
      </InputGroup.Prefix>
      <InputGroup.Input
        aria-label={placeholder}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Escape") onChange("");
        }}
        placeholder={placeholder}
        className={toneVariants({ tone: "white", className: "text-sm" })}
      />
      {value && (
        <InputGroup.Suffix>
          <GaiaButton
            isIconOnly
            size="sm"
            variant="raised-ghost"
            tone="faint"
            hoverTone="bright"
            aria-label="Clear search"
            onPress={() => onChange("")}
            className="size-7 min-w-7"
          >
            <Cancel01Icon className="size-3.5" />
          </GaiaButton>
        </InputGroup.Suffix>
      )}
    </InputGroup>
  );
}

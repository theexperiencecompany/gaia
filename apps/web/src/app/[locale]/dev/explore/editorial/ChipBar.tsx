"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ALL } from "../useExplore";

/** Categories as soft pills; the chosen one is filled, the rest are text until hovered. */
export function ChipBar({
  categories,
  value,
  onChange,
}: {
  categories: string[];
  value: string;
  onChange: (category: string) => void;
}) {
  return (
    <fieldset
      aria-label="Category"
      className="no-scrollbar -mx-5 flex min-w-0 gap-1 overflow-x-auto px-5 sm:mx-0 sm:flex-wrap sm:px-0"
    >
      {[ALL, ...categories].map((category) => {
        const isSelected = value === category;
        return (
          <GaiaButton
            key={category}
            size="sm"
            shape="pill"
            variant={isSelected ? "default-soft" : "quiet"}
            tone={isSelected ? "strong" : "muted"}
            hoverTone="bright"
            aria-pressed={isSelected}
            onPress={() => onChange(category)}
            className="h-8 min-w-0 shrink-0 text-[13px]"
          >
            {category === ALL ? "All" : category}
          </GaiaButton>
        );
      })}
    </fieldset>
  );
}

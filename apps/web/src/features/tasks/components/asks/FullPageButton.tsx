"use client";

import { ArrowExpand01Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";

/** From a card in the list to the same ask on a page of its own. */
export function FullPageButton({ onPress }: { onPress: () => void }) {
  return (
    <GaiaButton
      size="sm"
      variant="raised-ghost"
      tone="body"
      onPress={onPress}
      className="ml-auto text-sm"
    >
      <ArrowExpand01Icon className="size-3.5" />
      Full page
    </GaiaButton>
  );
}

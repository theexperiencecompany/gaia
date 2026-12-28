"use client";

import type { Mascot } from "@shared/api/generated";
import { useMemo } from "react";
import { useTemporaryChatStore } from "@/features/chat/live/temporaryChat";
import { useMascot } from "@/features/mascot/hooks/useMascot";

/** Hood up and shades on, over whatever the user dressed it in. */
const INCOGNITO = {
  headwear: "hoodie",
  eyewear: "shades",
  gag: undefined,
} satisfies Partial<Mascot>;

/** The user's GAIA as the chat on screen has it: undercover in a temporary one, from the moment it is chosen. */
export function useChatLook(): Mascot {
  const look = useMascot();
  const isTemporary = useTemporaryChatStore(
    ({ next, chat }) => next !== null || chat !== null,
  );
  // Kept between renders: a new look dresses it again.
  return useMemo(
    () => (isTemporary ? { ...look, ...INCOGNITO } : look),
    [look, isTemporary],
  );
}

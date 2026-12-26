"use client";

import { createContext, type ReactNode, useContext } from "react";
import type { Skin } from "@/features/landing/components/home/gaias/skins";

const DealtSkinsContext = createContext<readonly Skin[] | null>(null);

/** The order of skins this page was built with, for every small GAIA on it. */
export function DealtSkins({
  skins,
  children,
}: Readonly<{ skins: readonly Skin[]; children: ReactNode }>) {
  return <DealtSkinsContext value={skins}>{children}</DealtSkinsContext>;
}

export function useDealtSkins(): readonly Skin[] {
  const skins = useContext(DealtSkinsContext);
  if (!skins) throw new Error("A small GAIA needs DealtSkins around it");
  return skins;
}

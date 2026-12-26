import type { MascotLook } from "@shared/mascot/options";
import { useSyncExternalStore } from "react";

export type Skin = MascotLook["skin"];

/** The skins an orb goes through, mixed so that each looks nothing like the one before. */
export const SKINS: readonly Skin[] = [
  "koi-pond",
  "race-day",
  "lavender",
  "stained-glass",
  "bubblegum",
  "samurai",
  "great-wave",
  "cherry",
  "moss-garden",
  "titanium",
  "violet",
  "porcelain",
  "golden-hour",
  "mint",
  "astronaut",
  "disco",
  "terrazzo",
  "neon-city",
  "comic-print",
  "aurora",
];

export const nextSkin = (skin: Skin): Skin =>
  SKINS[(SKINS.indexOf(skin) + 1) % SKINS.length];

function shuffled<T>(items: readonly T[]): readonly T[] {
  const deck = [...items];
  for (let last = deck.length - 1; last > 0; last--) {
    const pick = Math.floor(Math.random() * (last + 1));
    [deck[last], deck[pick]] = [deck[pick], deck[last]];
  }
  return deck;
}

declare global {
  interface Window {
    /** This visit's order of skins, dealt by DealSkins before the page is drawn. */
    gaiaSkins?: readonly Skin[] | undefined;
  }
}

const deal = () => {
  window.gaiaSkins ??= shuffled(SKINS);
  return window.gaiaSkins;
};
const undealt = () => SKINS;
const neverChanges = () => () => undefined;

/** The skins in this visit's order, new on every load. The page's HTML has them undealt, and DealSkins puts that right. */
export const useDealtSkins = () =>
  useSyncExternalStore(neverChanges, deal, undealt);

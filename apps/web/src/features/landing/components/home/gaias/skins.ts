import { useSyncExternalStore } from "react";
import type { MascotLook } from "@/features/mascot/config/mascot";

export type Skin = MascotLook["skin"];

/** The skins an orb goes through, mixed so that each looks nothing like the one before. */
const SKINS: readonly Skin[] = [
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

export const skinPicture = (skin: Skin) =>
  `/images/mascot/skin/${skin}/thumb.webp`;

function shuffled<T>(items: readonly T[]): readonly T[] {
  const deck = [...items];
  for (let last = deck.length - 1; last > 0; last--) {
    const pick = Math.floor(Math.random() * (last + 1));
    [deck[last], deck[pick]] = [deck[pick], deck[last]];
  }
  return deck;
}

let dealt: readonly Skin[] | null = null;
const deal = () => {
  dealt ??= shuffled(SKINS);
  return dealt;
};
const neverChanges = () => () => undefined;

/** The skins in this visit's order, new on every load; null until the page is alive, as the server cannot know it. */
export const useDealtSkins = () =>
  useSyncExternalStore(neverChanges, deal, () => null);

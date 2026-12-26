import type { MascotLook } from "@shared/mascot/options";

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

/** The skins in a new order. The page deals them as it is built, so its HTML already shows them. */
export function dealSkins(): readonly Skin[] {
  const deck = [...SKINS];
  for (let last = deck.length - 1; last > 0; last--) {
    const pick = Math.floor(Math.random() * (last + 1));
    [deck[last], deck[pick]] = [deck[pick], deck[last]];
  }
  return deck;
}

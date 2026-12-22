import { MASCOT_SKINS } from "@/features/mascot/config/lookCatalog";
import type { MascotLook } from "@/features/mascot/config/mascot";
import { accessoriesIn } from "@/features/mascot/utils/composeLook";

const pick = <T>(from: readonly T[]): T =>
  from[Math.floor(Math.random() * from.length)];

const pickFrom = <T extends string>(looks: Readonly<Record<string, unknown>>) =>
  pick(Object.keys(looks)) as T;

const chance = (of: number) => Math.random() < of;

/** A random look, never the skin it has now, and never so much on that it hides GAIA. */
export function surpriseLook(now: MascotLook): MascotLook {
  const skins = Object.keys(MASCOT_SKINS).filter((skin) => skin !== now.skin);
  const look: MascotLook = {
    skin: pick(skins) as MascotLook["skin"],
    eye_style: now.eye_style,
    eye_colour: now.eye_colour,
  };
  // One thing on its head: a gag covers the same places a hat and glasses do.
  if (chance(0.25)) return { ...look, gag: pickFrom(accessoriesIn("gag")) };
  if (chance(0.6)) look.headwear = pickFrom(accessoriesIn("headwear"));
  if (chance(0.4)) look.eyewear = pickFrom(accessoriesIn("eyewear"));
  if (chance(0.3)) look.companion = pickFrom(accessoriesIn("companion"));
  return look;
}

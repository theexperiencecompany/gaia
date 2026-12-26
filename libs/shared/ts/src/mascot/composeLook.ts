import { MASCOT_ACCESSORIES } from "./accessoryCatalog";
import type {
  AccessoryLayer,
  AccessoryLook,
  MascotColours,
} from "./lookCatalog.types";
import { type BadgeText, badgeText, NAME_BADGE } from "./nameBadge";
import {
  ACCESSORY_SLOTS,
  type AccessorySlot,
  DEFAULT_MASCOT,
  EYE_COLOURS,
  type MascotLook,
} from "./options";
import { MASCOT_SKINS } from "./skinCatalog";

/** The animated file's picture settings, back to front, each filled by one flattened picture. */
export const PICTURE_SLOTS = [
  "skin",
  "lookBack",
  "lookBody",
  "lookFace",
  "lookTop",
] as const;

export type PictureSlot = (typeof PICTURE_SLOTS)[number];

/** The pixels the animated file lays its pictures out for: the shell covers the ball, the rest the whole figure. */
export const PICTURE_PX: Record<PictureSlot, number> = {
  skin: 880,
  lookBack: 1000,
  lookBody: 1000,
  lookFace: 1000,
  lookTop: 1000,
};

/** A look as the animated file takes it. */
export interface ComposedLook {
  size: number;
  colours: MascotColours;
  eyeStyle: MascotLook["eye_style"];
  /** Whether something sits on its head, so snow and clouds make room. */
  hasHat: boolean;
  /** The pictures each setting stacks, bottom first, as paths in `libs/shared/assets/mascot`. */
  pictures: Record<PictureSlot, string[]>;
  /** The name written over the top pictures, for the one accessory that shows it. */
  badge: BadgeText | null;
}

const PICTURE_SLOT: Record<AccessoryLayer, PictureSlot> = {
  back: "lookBack",
  body: "lookBody",
  face: "lookFace",
  top: "lookTop",
};

/** The order accessories stack in, bottom first: something silly goes over everything. */
const STACK: readonly AccessorySlot[] = [
  "earwear",
  "headwear",
  "neckwear",
  "eyewear",
  "companion",
  "gag",
];

export const skinThumb = (skin: MascotLook["skin"]): string =>
  `skin/${skin}/thumb.webp`;

export const eyeThumb = (style: MascotLook["eye_style"]): string =>
  `eyes/${style}.webp`;

export const accessoryThumb = (slot: AccessorySlot, id: string): string =>
  `${slot}/${id}/thumb.webp`;

/** The looks one slot can hold, by id. */
export const accessoriesIn = (
  slot: AccessorySlot,
): Readonly<Record<string, AccessoryLook>> => MASCOT_ACCESSORIES[slot];

/** The pictures an accessory is drawn with, as paths in `libs/shared/assets/mascot`. */
export const accessoryFiles = (
  slot: AccessorySlot,
  id: string,
): { layer: AccessoryLayer; path: string }[] =>
  // An app older than the accessory draws GAIA without it.
  (accessoriesIn(slot)[id]?.layers ?? []).map((layer) => ({
    layer,
    path: `${slot}/${id}/${layer}.webp`,
  }));

/** Turn a saved look into what the animated file needs to draw it. */
export function composeLook(look: MascotLook): ComposedLook {
  const skin = MASCOT_SKINS[look.skin];
  const eyes = EYE_COLOURS.find(({ id }) => id === look.eye_colour);
  const pictures: ComposedLook["pictures"] = {
    skin: [],
    lookBack: [],
    lookBody: [],
    lookFace: [],
    lookTop: [],
  };
  for (const layer of skin.layers) {
    const slot = layer === "shell" ? "skin" : PICTURE_SLOT[layer];
    pictures[slot].push(`skin/${look.skin}/${layer}.webp`);
  }
  for (const slot of STACK) {
    const id = look[slot];
    if (!id) continue;
    for (const { layer, path } of accessoryFiles(slot, id))
      pictures[PICTURE_SLOT[layer]].push(path);
  }
  // Behind the ball the nearest thing is the skin's own back, then the companion, then the gag.
  pictures.lookBack.reverse();
  return {
    size: skin.size,
    colours: eyes
      ? {
          ...skin.colours,
          eyeRim: eyes.rim,
          eyeLight: eyes.light,
          eyeGlow: eyes.glow,
        }
      : skin.colours,
    eyeStyle: look.eye_style,
    hasHat: Boolean(look.headwear ?? look.gag),
    pictures,
    badge:
      look.gag === NAME_BADGE
        ? badgeText(look.name || DEFAULT_MASCOT.name)
        : null,
  };
}

/** What a picture setting shows for a look, by name: the same name is the same picture. */
export function pictureKey(look: ComposedLook, slot: PictureSlot): string {
  const badge = slot === "lookTop" && look.badge ? look.badge.text : "";
  return [slot, ...look.pictures[slot], badge].filter(Boolean).join(" ");
}

/** A look's identity: equal for two looks drawn the same. */
export const lookKey = (look: MascotLook): string =>
  [
    look.skin,
    look.eye_style,
    look.eye_colour ?? "",
    ...ACCESSORY_SLOTS.map(({ slot }) => look[slot] ?? ""),
    look.gag === NAME_BADGE ? look.name : "",
  ].join("|");

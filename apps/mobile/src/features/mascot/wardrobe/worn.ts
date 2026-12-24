import { accessoriesIn, lookKey } from "@gaia/shared/mascot/composeLook";
import { MASCOT_SKINS } from "@gaia/shared/mascot/lookCatalog";
import {
  ACCESSORY_SLOTS,
  type AccessorySlot,
  EYE_COLOURS,
  type MascotLook,
  OUTFITS,
} from "@gaia/shared/mascot/options";
import { KINDS, type Page } from "./pages";

type Outfit = (typeof OUTFITS)[number];

/** Its own colour is GAIA; on a list of colours it is the blue one. */
export const skinName = (skin: MascotLook["skin"]): string =>
  skin === "gaia" ? "Blue" : MASCOT_SKINS[skin].label;

export const accessoryName = (slot: AccessorySlot, id: string): string =>
  accessoriesIn(slot)[id]?.label ?? id;

/** A look with one thing put on, or that place left empty. */
export const wearing = (
  look: MascotLook,
  slot: AccessorySlot,
  id: string | null,
): MascotLook => ({ ...look, [slot]: id });

/** An outfit takes the place of everything it wears; the eyes stay the person's own. */
export function dressedAs(look: MascotLook, outfit: Outfit): MascotLook {
  const { label: _label, ...worn } = outfit;
  const bare = Object.fromEntries(
    ACCESSORY_SLOTS.map(({ slot }) => [slot, null]),
  );
  return {
    name: look.name,
    eye_style: look.eye_style,
    eye_colour: look.eye_colour,
    ...bare,
    ...worn,
  };
}

/** The outfit it is wearing, whole; undefined once anything of it was changed. */
export const outfitOf = (look: MascotLook): Outfit | undefined =>
  OUTFITS.find((outfit) => lookKey(dressedAs(look, outfit)) === lookKey(look));

const eyesName = ({ eye_style, eye_colour }: MascotLook): string => {
  const style = eye_style === "pixel" ? "Pixel eyes" : "Smooth eyes";
  const colour = EYE_COLOURS.find(({ id }) => id === eye_colour);
  return colour ? `${style}, ${colour.id}` : `${style}, matching colour`;
};

/** What is picked on a page, in words, for the line under its name. */
export function pickedOn(page: Page, look: MascotLook): string {
  switch (page.tab) {
    case "colour":
      return skinName(look.skin);
    case "accessories": {
      const kind = KINDS[page.kind];
      if (!kind) return "";
      const id = look[kind.slot];
      return id ? accessoryName(kind.slot, id) : kind.none;
    }
    case "eyes":
      return eyesName(look);
    case "looks":
      return outfitOf(look)?.label ?? "No look picked";
  }
}

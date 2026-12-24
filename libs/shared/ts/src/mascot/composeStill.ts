import { composeLook, skinThumb } from "./composeLook";
import { MASCOT_SKINS } from "./lookCatalog";
import type { MascotLook } from "./options";

/** One picture of a still, and which of `stillBoxes` it fills. */
export interface StillLayer {
  /** Its path in `libs/shared/assets/mascot`. */
  path: string;
  box: "thumb" | "face" | "layer";
  /** The one colour it is painted, for the parts of the face. */
  tint?: string;
}

const FACE = "eyes/face";

/** The face over a skin's thumbnail, in the colours given. */
function faceLayers(look: MascotLook): StillLayer[] {
  const { colours } = composeLook(look);
  const eyes = look.eye_style;
  const part = (name: string, tint: string): StillLayer => ({
    path: `${FACE}/${name}.webp`,
    box: "face",
    tint,
  });
  return [
    part("screen-base", colours.screen),
    part("screen-mid", colours.screenMid),
    part("screen-deep", colours.screenDeep),
    part(`${eyes}-glow`, colours.eyeGlow),
    part(`${eyes}-rim`, colours.eyeRim),
    ...(eyes === "smooth" ? [part("smooth-light", colours.eyeLight)] : []),
    { path: `${FACE}/${eyes}-shine.webp`, box: "face" },
  ];
}

/** The pictures of a GAIA standing still, back to front. */
export function composeStill(look: MascotLook): StillLayer[] {
  const { pictures } = composeLook(look);
  // Its thumbnail already shows a skin's own rings and rays.
  const own = new Set(
    MASCOT_SKINS[look.skin].layers.map(
      (layer) => `skin/${look.skin}/${layer}.webp`,
    ),
  );
  const worn = (paths: readonly string[]): StillLayer[] =>
    paths
      .filter((path) => !own.has(path))
      .map((path) => ({ path, box: "layer" }));
  const isPlainFace = look.eye_style === "smooth" && !look.eye_colour;
  return [
    ...worn(pictures.lookBack),
    { path: skinThumb(look.skin), box: "thumb" },
    ...(isPlainFace ? [] : faceLayers(look)),
    ...worn(pictures.lookBody),
    ...worn(pictures.lookFace),
    ...worn(pictures.lookTop),
  ];
}

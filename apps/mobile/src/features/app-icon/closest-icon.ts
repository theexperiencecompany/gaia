import {
  ACCESSORY_SLOTS,
  type MascotLook,
  SKIN_GROUPS,
} from "@gaia/shared/mascot/options";
import { MASCOT_SKINS } from "@gaia/shared/mascot/skinCatalog";
import { APP_ICONS, type AppIcon, GAIA_ICON } from "./catalog";

/** Hue says more about whose GAIA it is than how light it is. */
const HUE_COUNTS = 3;
/** A shell's light edge is nearly white on every skin; its dark one has the colour. */
const LIGHT_EDGE_COUNTS = 0.2;

/** A colour as the eye sees it (OKLab): how light, then where between green and red, and blue and yellow. */
function seen(hex: string): readonly [number, number, number] {
  const [r = 0, g = 0, b = 0] = [1, 3, 5].map((at) => {
    const share = Number.parseInt(hex.slice(at, at + 2), 16) / 255;
    return share <= 0.04045 ? share / 12.92 : ((share + 0.055) / 1.055) ** 2.4;
  });
  const l = Math.cbrt(0.4122 * r + 0.5363 * g + 0.0514 * b);
  const m = Math.cbrt(0.2119 * r + 0.6807 * g + 0.1074 * b);
  const s = Math.cbrt(0.0883 * r + 0.2817 * g + 0.63 * b);
  return [
    0.2105 * l + 0.7936 * m - 0.0041 * s,
    1.978 * l - 2.4286 * m + 0.4506 * s,
    0.0259 * l + 0.7828 * m - 0.8087 * s,
  ];
}

function coloursApart(one: string, other: string): number {
  const [light, red, yellow] = seen(one);
  const [light2, red2, yellow2] = seen(other);
  return Math.hypot(
    light - light2,
    HUE_COUNTS * (red - red2),
    HUE_COUNTS * (yellow - yellow2),
  );
}

/** How unlike two skins look, by their shells. */
function skinsApart(one: MascotLook["skin"], other: MascotLook["skin"]) {
  if (one === other) return 0;
  const { edgeLight, edgeDark } = MASCOT_SKINS[one].colours;
  const another = MASCOT_SKINS[other].colours;
  return (
    coloursApart(edgeDark, another.edgeDark) +
    LIGHT_EDGE_COUNTS * coloursApart(edgeLight, another.edgeLight)
  );
}

/** What both wear, less what the icon wears and they do not. */
const sharedClothes = (icon: AppIcon, look: MascotLook): number =>
  ACCESSORY_SLOTS.reduce((score, { slot }) => {
    const worn = icon.look[slot];
    if (!worn) return score;
    return score + (worn === look[slot] ? 1 : -1);
  }, 0);

const isDressedFor = (icon: AppIcon, look: MascotLook): boolean =>
  icon.look.skin === look.skin &&
  ACCESSORY_SLOTS.every(
    ({ slot }) => (icon.look[slot] ?? null) === (look[slot] ?? null),
  ) &&
  ACCESSORY_SLOTS.some(({ slot }) => icon.look[slot]);

const PLAIN = new Set(SKIN_GROUPS[0]?.skins);

/** With no icon in their skin, a plain colour stands in: another pattern would be someone else's GAIA. */
const canStandFor = (icon: AppIcon, look: MascotLook): boolean =>
  icon.look.skin === look.skin || PLAIN.has(icon.look.skin);

/** The icon most like someone's GAIA: the nearest skin, then the one dressed most like it. */
export function closestIcon(look: MascotLook): AppIcon {
  const candidates = APP_ICONS.filter(
    (icon) =>
      canStandFor(icon, look) && (!icon.isOccasion || isDressedFor(icon, look)),
  );
  return candidates.reduce((best, icon) => {
    const nearer =
      skinsApart(best.look.skin, look.skin) -
      skinsApart(icon.look.skin, look.skin);
    if (nearer !== 0) return nearer > 0 ? icon : best;
    return sharedClothes(icon, look) > sharedClothes(best, look) ? icon : best;
  }, GAIA_ICON);
}

import { LIGHT_PALETTE, type LightPalette } from "@/config/theme/palette";
import { oklchToHex } from "@/lib/theme/contrast";

/** A palette is one hue, how much of it, and how light each layer is; the eye reads equal steps as equal. */
interface Recipe {
  hue: number;
  chroma: number;
  /** Lightness, 0 to 100. */
  page: number;
  sidebar: number;
  card: number;
  well: number;
  control: number;
  hover: number;
}

const hex = (lightness: number, chroma: number, hue: number) =>
  oklchToHex(`oklch(${lightness}% ${chroma} ${hue})`);

function build(r: Recipe): LightPalette {
  const at = (lightness: number) =>
    lightness >= 100 ? "#ffffff" : hex(lightness, r.chroma, r.hue);
  const ink = (lightness: number) =>
    hex(lightness, Math.min(r.chroma * 1.8, 0.022), r.hue);
  const strong = ink(21);
  return {
    surfaces: {
      ...LIGHT_PALETTE.surfaces,
      "primary-bg": at(r.page),
      "secondary-bg": at(r.sidebar),
      "panel-bg": at(Math.min(100, r.page + 1)),
      "zinc-950": at(r.sidebar - 0.5),
      "zinc-900": at(r.well),
      "zinc-800": at(r.card),
      "zinc-700": at(r.control),
      "zinc-600": at(r.hover),
      white: strong,
    },
    ink: {
      ...LIGHT_PALETTE.ink,
      white: strong,
      "zinc-50": ink(15),
      "zinc-100": strong,
      "zinc-200": ink(27),
      "zinc-300": ink(36),
      "zinc-400": ink(43),
      "zinc-500": ink(47),
      "zinc-600": ink(54),
      "zinc-700": ink(69),
    },
    lines: {
      ...LIGHT_PALETTE.lines,
      white: strong,
      "zinc-900": at(93.5),
      "zinc-800": at(90),
      "zinc-700": at(86),
      "zinc-600": at(80),
    },
  };
}

/** White cards on a tinted page, with panels white too and grey only inside a card. */
function buildLifted(recipe: Omit<Recipe, "card" | "well">) {
  const inCard = hex(recipe.page + 0.6, recipe.chroma, recipe.hue);
  return {
    palette: build({ ...recipe, card: 100, well: 100 }),
    wellInCard: inCard,
  };
}

export interface PalettePreset {
  id: string;
  name: string;
  /** The idea, in one line. */
  note: string;
  palette: LightPalette;
  /** Set when cards are white: a panel is then white on the page and this grey inside a card. */
  wellInCard?: string;
}

export const PALETTE_PRESETS: readonly PalettePreset[] = [
  {
    id: "current",
    name: "Current",
    note: "Cool grey, dark's layers mirrored",
    palette: LIGHT_PALETTE,
  },
  {
    id: "paper",
    name: "Paper",
    note: "White page, soft grey cards. Like ChatGPT and Vercel",
    palette: build({
      hue: 286,
      chroma: 0.002,
      page: 100,
      sidebar: 98,
      card: 96,
      well: 98.4,
      control: 91.5,
      hover: 87,
    }),
  },
  {
    id: "lifted",
    name: "Lifted",
    note: "Grey page, white cards. Like Apple Settings and Linear",
    ...buildLifted({
      hue: 286,
      chroma: 0.004,
      page: 96.2,
      sidebar: 94,
      control: 90.5,
      hover: 86.5,
    }),
  },
  {
    id: "sky",
    name: "Sky",
    note: "White cards on a page tinted with GAIA's own blue",
    ...buildLifted({
      hue: 235,
      chroma: 0.008,
      page: 96.8,
      sidebar: 94.4,
      control: 90.6,
      hover: 86.5,
    }),
  },
  {
    id: "mist",
    name: "Mist",
    note: "White page, blue-grey cards. Like Stripe and GitHub",
    palette: build({
      hue: 250,
      chroma: 0.008,
      page: 100,
      sidebar: 98,
      card: 96,
      well: 98.5,
      control: 91.5,
      hover: 87,
    }),
  },
  {
    id: "ivory",
    name: "Ivory",
    note: "Warm paper and cream. Like Claude",
    palette: build({
      hue: 98,
      chroma: 0.009,
      page: 98.2,
      sidebar: 96.6,
      card: 94,
      well: 99.4,
      control: 90,
      hover: 86,
    }),
  },
  {
    id: "stone",
    name: "Stone",
    note: "White cards on warm stone. Like Notion",
    ...buildLifted({
      hue: 75,
      chroma: 0.004,
      page: 97,
      sidebar: 95,
      control: 91,
      hover: 87,
    }),
  },
];

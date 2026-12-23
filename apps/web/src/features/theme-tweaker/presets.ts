import { LIGHT_PALETTE, type LightPalette } from "@/config/theme/palette";

/** A published palette laid onto GAIA's layers, in the source's own hex. */
interface Published {
  page: string;
  sidebar: string;
  card: string;
  /** A panel inside a card. */
  well: string;
  control: string;
  hover: string;
  text: string;
  textSoft: string;
  textMuted: string;
}

export interface PalettePreset {
  id: string;
  name: string;
  /** The look, in one line. */
  note: string;
  palette: LightPalette;
  wellInCard?: string;
  /** A dark sidebar beside the light page. */
  darkSidebar?: string;
}

function publish(
  name: string,
  note: string,
  c: Published,
  darkSidebar?: string,
): PalettePreset {
  return {
    id: name.toLowerCase().replaceAll(" ", "-"),
    name,
    note,
    wellInCard: c.well,
    darkSidebar,
    palette: {
      surfaces: {
        ...LIGHT_PALETTE.surfaces,
        "primary-bg": c.page,
        "secondary-bg": c.sidebar,
        "panel-bg": c.page,
        "zinc-950": c.sidebar,
        "zinc-900": c.card,
        "zinc-800": c.card,
        "zinc-700": c.control,
        "zinc-600": c.hover,
        white: c.text,
      },
      ink: {
        ...LIGHT_PALETTE.ink,
        white: c.text,
        "zinc-50": c.text,
        "zinc-100": c.text,
        "zinc-200": c.text,
        "zinc-300": c.textSoft,
        "zinc-400": c.textSoft,
        "zinc-500": c.textMuted,
        "zinc-600": c.textMuted,
      },
      lines: {
        ...LIGHT_PALETTE.lines,
        white: c.text,
        "zinc-900": c.control,
        "zinc-800": c.control,
        "zinc-700": c.hover,
        "zinc-600": c.hover,
      },
    },
  };
}

const STRIPE: Published = {
  page: "#f6f9fc",
  sidebar: "#e5edf5",
  card: "#ffffff",
  well: "#f2f7fe",
  control: "#d4dee9",
  hover: "#bac8da",
  text: "#061b31",
  textSoft: "#273951",
  textMuted: "#50617a",
};

/** Hexes read from each product's own stylesheet or the theme's own repository, December 2026. */
export const PALETTE_PRESETS: readonly PalettePreset[] = [
  {
    id: "current",
    name: "Current",
    note: "What the PR has now",
    palette: LIGHT_PALETTE,
  },
  publish("Stripe", "Icy blue greys, navy text", STRIPE),
  publish(
    "Stripe Navy",
    "The same with Stripe's navy sidebar",
    STRIPE,
    "#0d253d",
  ),
  publish("Family", "White cards floating on open sky", {
    page: "#d8ecfc",
    sidebar: "#ffffff",
    card: "#ffffff",
    well: "#f4f4f4",
    control: "#ededed",
    hover: "#eae6dd",
    text: "#121212",
    textSoft: "#2b2f43",
    textMuted: "#2b2f43",
  }),
  publish(
    "Slack",
    "Aubergine sidebar, lilac cards",
    {
      page: "#ffffff",
      sidebar: "#f5f4f5",
      card: "#f9f0ff",
      well: "#ffffff",
      control: "#eadcf4",
      hover: "#c9c9c9",
      text: "#181818",
      textSoft: "#481a54",
      textMuted: "#481a54",
    },
    "#481a54",
  ),
  publish("PostHog", "Sage paper, black ink, a bit loud", {
    page: "#eeefe9",
    sidebar: "#e5e7e0",
    card: "#ffffff",
    well: "#faf8f3",
    control: "#d0d1c9",
    hover: "#d0d1c9",
    text: "#151515",
    textSoft: "#4d4f46",
    textMuted: "#4d4f46",
  }),
  publish("Superhuman", "Warm linen, near-black text", {
    page: "#f2f0eb",
    sidebar: "#e8e5df",
    card: "#fcfaf7",
    well: "#f2f0eb",
    control: "#dedbd5",
    hover: "#bfbcb6",
    text: "#141413",
    textSoft: "#474543",
    textMuted: "#73716d",
  }),
  publish("Flexoki", "Inky paper, like a printed book", {
    page: "#f2f0e5",
    sidebar: "#e6e4d9",
    card: "#fffcf0",
    well: "#f2f0e5",
    control: "#dad8ce",
    hover: "#cecdc3",
    text: "#100f0f",
    textSoft: "#575653",
    textMuted: "#6f6e69",
  }),
  publish("Rose Pine Dawn", "Peach dawn, plum text", {
    page: "#faf4ed",
    sidebar: "#f2e9e1",
    card: "#fffaf3",
    well: "#f4ede8",
    control: "#dfdad9",
    hover: "#cecacd",
    text: "#464261",
    textSoft: "#464261",
    textMuted: "#797593",
  }),
  publish("Catppuccin Latte", "Lavender grey, soft indigo text", {
    page: "#dce0e8",
    sidebar: "#ccd0da",
    card: "#eff1f5",
    well: "#e6e9ef",
    control: "#bcc0cc",
    hover: "#acb0be",
    text: "#4c4f69",
    textSoft: "#4c4f69",
    textMuted: "#5c5f77",
  }),
];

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
  /** Selected rows and small buttons in the sidebar, when lighter than the page's. */
  sidebarControl?: string;
  /** GAIA's messages, when cards have no fill of their own. */
  bubble?: string;
}

function publish(name: string, note: string, c: Published): PalettePreset {
  return {
    id: name.toLowerCase().replaceAll(" ", "-"),
    name,
    note,
    wellInCard: c.well,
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

/** Hexes read from each product's own app and site stylesheets, December 2026. */
export const PALETTE_PRESETS: readonly PalettePreset[] = [
  {
    ...publish(
      "GAIA Mix",
      "Notion's white and warm greys, filled cards, no outlines",
      {
        page: "#ffffff",
        sidebar: "#f9f8f7",
        card: "#f5f4f2",
        well: "#ffffff",
        control: "#e8e6e2",
        hover: "#dcd9d4",
        text: "#32302c",
        textSoft: "#5f5c55",
        textMuted: "#6b6861",
      },
    ),
    bubble: "#f0efed",
    sidebarControl: "#f0efed",
  },
  {
    id: "current",
    name: "Current",
    note: "What the PR has now",
    palette: LIGHT_PALETTE,
  },
];

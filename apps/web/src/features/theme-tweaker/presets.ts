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
  /** Cards are the page's own white, told apart by a hairline in this colour. */
  outline?: string;
  /** Selected rows and small buttons in the sidebar, when lighter than the page's. */
  sidebarControl?: string;
  /** GAIA's messages, when cards have no fill of their own. */
  bubble?: string;
  /** Main buttons in this colour instead of GAIA's blue. */
  solid?: string;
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
    id: "current",
    name: "Current",
    note: "What the PR has now",
    palette: LIGHT_PALETTE,
  },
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
    ...publish("ElevenLabs", "Pure white, hairlines, black buttons", {
      page: "#ffffff",
      sidebar: "#fafafa",
      card: "#ffffff",
      well: "#fafafa",
      control: "#f4f4f5",
      hover: "#e5e5e5",
      text: "#0f0f10",
      textSoft: "#525252",
      textMuted: "#696969",
    }),
    outline: "#e5e5e5",
    bubble: "#f4f4f5",
    solid: "#0f0f10",
  },
  {
    ...publish(
      "ElevenLabs Warm",
      "Their site: off-white, stone, black buttons",
      {
        page: "#fdfcfc",
        sidebar: "#f5f3f1",
        card: "#ffffff",
        well: "#fdfcfc",
        control: "#ebe8e4",
        hover: "#dedad5",
        text: "#0f0f10",
        textSoft: "#525252",
        textMuted: "#696969",
      },
    ),
    outline: "#ebe8e4",
    bubble: "#f5f3f1",
    solid: "#0f0f10",
  },
  {
    ...publish("Notion", "White page, warm grey sidebar, GAIA blue buttons", {
      page: "#ffffff",
      sidebar: "#f9f8f7",
      card: "#ffffff",
      well: "#f9f8f7",
      control: "#f0efed",
      hover: "#e3e1dd",
      text: "#32302c",
      textSoft: "#5f5c55",
      textMuted: "#6e6b64",
    }),
    outline: "#e8e6e3",
    bubble: "#f0efed",
  },
];

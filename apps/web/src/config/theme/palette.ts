/**
 * GAIA's light colours: the one place they are written.
 *
 * Components keep writing `bg-zinc-800 text-zinc-400`. Tailwind resolves a colour per
 * property, so a card gets lighter while its text gets darker. Dark always reads
 * Tailwind's own colour, so nothing here can change it, and a shade listed nowhere looks
 * the same in both themes. After an edit run `pnpm palette`.
 */
type Shades = Readonly<Record<string, string>>;

export interface LightPalette {
  /** Page, sidebar, cards, wells and controls. */
  surfaces: Shades;
  /** Text and icons. */
  ink: Shades;
  /** Borders, dividers and rings. */
  lines: Shades;
}

export const LIGHT_PALETTE: LightPalette = {
  surfaces: {
    "primary-bg": "#f6f6f8",
    "secondary-bg": "#ebebef",
    "panel-bg": "#fbfbfc",
    "zinc-950": "#eaeaee",
    "zinc-900": "#ffffff",
    "zinc-800": "#dcdce1",
    "zinc-700": "#c3c3c9",
    "zinc-600": "#b0b0b7",
    "zinc-500": "#a1a1aa",
    white: "#18181b",
    "accent-deep": "#d6f2fd",
    selection: "#b8e9ff",
  },
  ink: {
    white: "#18181b",
    "zinc-50": "#09090b",
    "zinc-100": "#18181b",
    "zinc-200": "#27272a",
    "zinc-300": "#3f3f46",
    "zinc-400": "#52525b",
    "zinc-500": "#5c5c65",
    "zinc-600": "#6b6b74",
    "zinc-700": "#9a9aa3",
    accent: "#00628c",
    success: "#0a6b33",
    warning: "#7a4f00",
    danger: "#a80b42",
    "warning-300": "#8a5a00",
    "warning-400": "#8a5a00",
    "warning-500": "#a86d00",
    reddit: "#c23400",
    twitter: "#0b6bab",
    "over-limit": "#c4231a",
  },
  lines: {
    white: "#18181b",
    "zinc-900": "#e6e6ea",
    "zinc-800": "#d4d4da",
    "zinc-700": "#c4c4cb",
    "zinc-600": "#b2b2bb",
    "zinc-500": "#a1a1aa",
  },
};

/**
 * Greys that keep one value in both themes, on purpose: dark ink and pale fills belong to
 * things that are light everywhere, like a receipt or a white button. A grey used in the
 * app that is neither here nor above fails theme-palette.test.ts, so none is forgotten.
 */
export const SAME_IN_BOTH_THEMES: Readonly<Record<string, readonly string[]>> =
  {
    "background-color": [
      "zinc-50",
      "zinc-100",
      "zinc-200",
      "zinc-300",
      "zinc-400",
      "gray-300",
    ],
    "text-color": ["zinc-800", "zinc-900", "zinc-950"],
    "border-color": [
      "zinc-100",
      "zinc-300",
      "zinc-400",
      "gray-200",
      "gray-300",
    ],
    fill: ["zinc-800"],
  };

const HUES = [
  "red",
  "orange",
  "amber",
  "yellow",
  "lime",
  "green",
  "emerald",
  "teal",
  "cyan",
  "sky",
  "blue",
  "indigo",
  "violet",
  "purple",
  "fuchsia",
  "pink",
  "rose",
];
/** Status text is pale on dark and deep on light: `text-red-400` reads as red-700. */
const HUE_INK_STEPS: Shades = {
  200: "800",
  300: "800",
  400: "700",
  500: "700",
};
/** Hues whose 700 is still too pale to read on a light card; they go one step deeper. */
const PALE_HUES = new Set([
  "orange",
  "amber",
  "yellow",
  "lime",
  "green",
  "emerald",
  "teal",
  "cyan",
  "sky",
  "pink",
  "rose",
]);
/** Deep tinted wells (red-950) become pale ones. */
const HUE_SURFACE_STEPS: Shades = { 900: "200", 950: "100" };

const hueSteps = (steps: Shades, hues: Iterable<string> = HUES): Shades =>
  Object.fromEntries(
    [...hues].flatMap((hue) =>
      Object.entries(steps).map(([from, to]) => [
        `${hue}-${from}`,
        `var(--color-${hue}-${to})`,
      ]),
    ),
  );

/** `gray` is written in a few places for what zinc is everywhere else. */
const withGray = (shades: Shades): Shades => ({
  ...shades,
  ...Object.fromEntries(
    Object.entries(shades).flatMap(([name, value]) =>
      name.startsWith("zinc-") ? [[name.replace("zinc", "gray"), value]] : [],
    ),
  ),
});

export interface ThemeToken {
  /** The CSS variable Tailwind reads for this colour on this property. */
  token: string;
  /** The Tailwind colour name, whose own value is the dark one. */
  color: string;
  light: string;
}

/** Every variable that differs by theme, one per Tailwind property namespace and colour. */
export function themeTokens({
  surfaces,
  ink,
  lines,
}: LightPalette): ThemeToken[] {
  const text = {
    ...withGray(ink),
    ...hueSteps(HUE_INK_STEPS),
    ...hueSteps({ 400: "800", 500: "800" }, PALE_HUES),
  };
  const line = withGray(lines);
  const namespaces: Record<string, Shades> = {
    "background-color": {
      ...withGray(surfaces),
      ...hueSteps(HUE_SURFACE_STEPS),
    },
    "text-color": text,
    "placeholder-color": withGray(ink),
    fill: text,
    stroke: text,
    "border-color": line,
    "divide-color": line,
    "ring-color": line,
    "outline-color": line,
    "text-decoration-color": text,
    "caret-color": withGray(ink),
  };
  return Object.entries(namespaces).flatMap(([namespace, shades]) =>
    Object.entries(shades).map(([color, light]) => ({
      token: `--${namespace}-${color}`,
      color,
      light,
    })),
  );
}

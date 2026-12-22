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
    "primary-bg": "#f8f8fa",
    "secondary-bg": "#f0f0f3",
    "zinc-950": "#f1f1f3",
    "zinc-900": "#ffffff",
    "zinc-800": "#ededf0",
    "zinc-700": "#dfdfe4",
    "zinc-600": "#cfcfd6",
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
    "zinc-500": "#63636c",
    "zinc-600": "#6b6b74",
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
    "zinc-900": "#ececef",
    "zinc-800": "#e2e2e6",
    "zinc-700": "#d4d4d8",
    "zinc-600": "#c2c2c9",
    "zinc-500": "#a1a1aa",
  },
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
/** The pale hues need one step more to be readable. */
const PALE_HUES = new Set(["orange", "amber", "yellow", "lime"]);
/** Deep tinted wells (`bg-red-950/40`) become pale ones. */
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
    Object.entries(shades)
      .filter(([name]) => name.startsWith("zinc-"))
      .map(([name, value]) => [name.replace("zinc", "gray"), value]),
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
    "background-color": { ...surfaces, ...hueSteps(HUE_SURFACE_STEPS) },
    "text-color": text,
    "placeholder-color": withGray(ink),
    fill: text,
    stroke: text,
    "border-color": line,
    "divide-color": line,
    "ring-color": line,
  };
  return Object.entries(namespaces).flatMap(([namespace, shades]) =>
    Object.entries(shades).map(([color, light]) => ({
      token: `--${namespace}-${color}`,
      color,
      light,
    })),
  );
}

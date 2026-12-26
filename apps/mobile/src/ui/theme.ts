import { StyleSheet } from "react-native";
import { useCSSVariable, useUniwind } from "uniwind";

/**
 * The colours a React Native style reads, each a role from the table web and the phone share
 * (libs/shared/ts/src/styles/colors.css) or the phone's own few (global.css).
 */
const ROLES = {
  bg: "--color-page",
  /** The page colour at 94% and at none: the ends of a fade into the page. */
  bgVeil: "--color-page-veil",
  bgClear: "--color-page-clear",
  /** The page colour over words that something is still going on in. */
  sweep: "--color-sweep",
  bgElevated: "--color-panel",
  control: "--color-control",
  /** Inline code in a message. */
  code: "--color-code",
  card: "--color-card",
  /** GAIA's message and the message box, a step darker than a card in light. */
  bubble: "--color-input",
  surface: "--color-tint",
  surfaceStrong: "--color-tint-strong",
  hairline: "--color-hairline",
  hairlineStrong: "--color-line-strong",
  iconEdge: "--color-icon-edge",
  text: "--color-ink-strong",
  textSecondary: "--color-ink-muted",
  textMuted: "--color-ink-faint",
  accent: "--color-accent",
  /** The accent as words, which light deepens to be readable. */
  accentText: "--text-color-accent",
  onAccent: "--color-accent-foreground",
  /** The accent behind a whole card. */
  accentWash: "--color-accent-wash",
  accentBorder: "--color-accent-line",
  /** The accent at rest: a step still being answered. */
  accentTrack: "--color-accent-track",
  /** The main button: black on a light page, white on a dark one. */
  contrast: "--color-contrast",
  onContrast: "--color-on-contrast",
  danger: "--color-danger",
  dangerText: "--text-color-danger",
  warning: "--color-warning",
  warningText: "--text-color-warning",
  success: "--color-success",
  successText: "--text-color-success",
  glassFallback: "--color-glass-fallback",
  scrim: "--color-dim",
  onDark: "--color-on-dark",
} as const;

export type Colors = Record<keyof typeof ROLES, string>;

const NAMES = Object.keys(ROLES) as (keyof typeof ROLES)[];
const VARIABLES = Object.values(ROLES);

/** The colours of the theme on screen; inside a ScopedTheme, of that theme. */
export function useColors(): Colors {
  const values = useCSSVariable(VARIABLES);
  return Object.fromEntries(
    NAMES.map((name, index) => [name, String(values[index])]),
  ) as Colors;
}

/** StyleSheet.create for styles that hold colours: one sheet per theme, made when first shown. */
export function themedStyles<Styles extends StyleSheet.NamedStyles<Styles>>(
  create: (colors: Colors) => Styles,
): () => Styles {
  const sheets = new Map<string, Styles>();
  // biome-ignore lint/correctness/noComponentHookFactories: a sheet factory, called once per file at module load
  return function useThemedStyles() {
    const colors = useColors();
    // The colours arrive a render after the theme's name, so a sheet is kept by what it was made of.
    const key = NAMES.map((name) => colors[name]).join();
    const made = sheets.get(key);
    if (made) return made;
    const sheet = StyleSheet.create(create(colors)) as Styles;
    sheets.set(key, sheet);
    return sheet;
  };
}

/** The theme on screen, for the few native views that take a colour scheme. */
export const useThemeName = (): "light" | "dark" =>
  useUniwind().theme === "light" ? "light" : "dark";

export const fonts = {
  /** Large titles. One name, so another face can take its place. */
  title: "Inter_600SemiBold",
  regular: "Inter_400Regular",
  medium: "Inter_500Medium",
  semibold: "Inter_600SemiBold",
  bold: "Inter_700Bold",
  mono: "AnonymousPro_400Regular",
  monoBold: "AnonymousPro_700Bold",
} as const;

export const radii = {
  sm: 10,
  md: 14,
  lg: 20,
  xl: 26,
  pill: 999,
} as const;

export const layout = {
  gutter: 16,
  headerHeight: 76,
  sidebarWidth: 340,
} as const;

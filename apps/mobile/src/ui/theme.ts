import { StyleSheet } from "react-native";

export const colors = {
  bg: "#111111",
  /** The page colour at 94% and at none: the ends of a fade into the page. */
  bgVeil: "rgba(17,17,17,0.94)",
  bgClear: "rgba(17,17,17,0)",
  bgElevated: "#18181b",
  control: "#27272a",
  /** The one main button on a screen, and the ring round what is picked. */
  contrast: "#ffffff",
  onContrast: "#000000",
  panel: "rgba(24,24,27,0.72)",
  surface: "rgba(255,255,255,0.06)",
  surfaceStrong: "rgba(255,255,255,0.10)",
  hairline: "rgba(255,255,255,0.10)",
  hairlineStrong: "rgba(255,255,255,0.16)",
  text: "#fafafa",
  textSecondary: "#a1a1aa",
  textMuted: "#71717a",
  accent: "#00bbff",
  accentSoft: "rgba(0,187,255,0.14)",
  accentBorder: "rgba(0,187,255,0.35)",
  danger: "#ff6b6b",
  dangerSoft: "rgba(255,107,107,0.14)",
  success: "#34d399",
  userBubble: "rgba(255,255,255,0.085)",
  userBubbleBorder: "rgba(255,255,255,0.09)",
  glassTint: "rgba(39,39,42,0.55)",
  scrim: "rgba(0,0,0,0.55)",
} as const;

/** The colours of the theme on screen. */
export const useColors = () => colors;

/** Styles made from the theme's colours, as a hook. */
export function themedStyles<S extends StyleSheet.NamedStyles<S>>(
  create: (palette: typeof colors) => S & StyleSheet.NamedStyles<S>,
): () => S {
  const sheet = StyleSheet.create(create(colors)) as S;
  return () => sheet;
}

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

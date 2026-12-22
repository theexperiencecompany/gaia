export const colors = {
  bg: "#05070d",
  bgElevated: "#0a101c",
  panel: "rgba(9,13,22,0.72)",
  surface: "rgba(255,255,255,0.06)",
  surfaceStrong: "rgba(255,255,255,0.10)",
  hairline: "rgba(255,255,255,0.10)",
  hairlineStrong: "rgba(255,255,255,0.16)",
  text: "#f4f6fb",
  textSecondary: "#a8b2c5",
  textMuted: "#737e93",
  accent: "#00bbff",
  accentSoft: "rgba(0,187,255,0.14)",
  accentBorder: "rgba(0,187,255,0.35)",
  danger: "#ff6b6b",
  dangerSoft: "rgba(255,107,107,0.14)",
  success: "#34d399",
  userBubble: "rgba(255,255,255,0.085)",
  userBubbleBorder: "rgba(255,255,255,0.09)",
  glassTint: "rgba(12,18,30,0.55)",
  scrim: "rgba(2,4,8,0.55)",
} as const;

export const fonts = {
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
  headerHeight: 52,
  sidebarWidth: 340,
} as const;

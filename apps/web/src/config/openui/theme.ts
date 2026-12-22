// Import from the ThemeProvider subpath, not the package barrel. The barrel
// (@openuidev/react-ui) statically pulls in recharts, react-markdown,
// react-syntax-highlighter and react-day-picker (~1.5-2 MB), which then land on
// EVERY route via RootProviders — including the desktop login screen. The
// subpath re-exports createTheme + ThemeProvider with none of that weight.
import { createTheme } from "@openuidev/react-ui/ThemeProvider";

/**
 * GAIA OpenUI theme.
 *
 * Maps `@openuidev/react-ui`'s `--openui-*` tokens onto GAIA's palette
 * variables, so one theme serves dark and light; applied via `<ThemeProvider mode="dark" darkTheme={gaiaOpenUITheme}>`.
 * Verified against the library CSS: `foreground`→Card "card" zinc-800
 * (#27272a), `sunk`→Card "sunk" zinc-900 (#18181b), `textNeutral*`→body/label
 * zinc-100/400/500, `radius3xl`(Card)=16px=GAIA `rounded-2xl`.
 */

/**
 * GAIA's chart palette (DESIGN.md), the one source for every chart's series colours.
 * react-ui themes carry none, so the chart components pass it as customPalette.
 */
export const CHART_PALETTE = [
  "#00bbff",
  "#34d399",
  "#60a5fa",
  "#f472b6",
  "#fb923c",
];
/** The pie and radial variant of CHART_PALETTE, as documented in DESIGN.md. */
export const PIE_PALETTE = [
  "#00bbff",
  "#34d399",
  "#60a5fa",
  "#a78bfa",
  "#f472b6",
];

/** A translucent step over whatever is behind it: white in dark, ink in light. */
const overlay = (percent: number) =>
  `color-mix(in srgb, var(--background-color-white) ${percent}%, transparent)`;

export const gaiaOpenUITheme = createTheme({
  // ── Surfaces ────────────────────────────────────────────────────────────
  background: "var(--background-color-zinc-900)", // zinc-900 base
  foreground: "var(--background-color-zinc-800)", // zinc-800 — Card "card" surface (outer)
  popoverBackground: "var(--background-color-zinc-800)",
  sunk: "var(--background-color-zinc-900)", // zinc-900 — Card "sunk" well (nested)
  sunkLight: overlay(2),
  sunkDeep: overlay(8),
  elevatedLight: overlay(4),
  elevated: overlay(6),
  elevatedStrong: overlay(12),
  elevatedIntense: overlay(24),
  overlay: "rgba(0,0,0,0.6)",

  // ── Text ────────────────────────────────────────────────────────────────
  textNeutralPrimary: "var(--text-color-zinc-100)", // zinc-100
  textNeutralSecondary: "var(--text-color-zinc-400)", // zinc-400
  textNeutralTertiary: "var(--text-color-zinc-500)", // zinc-500
  textNeutralLink: "var(--text-color-accent)",
  textBrand: "var(--text-color-accent)",
  textAccentPrimary: "#000000", // text on a primary (#00bbff) fill

  // ── Brand / interactive ─────────────────────────────────────────────────
  interactiveAccentDefault: "#00bbff",
  interactiveAccentHover: "#33c9ff",
  interactiveAccentPressed: "#00a6e0",
  interactiveAccentDisabled: "rgba(0,187,255,0.4)",

  // ── Status (text + tinted backgrounds + emphasis borders) ───────────────
  textSuccessPrimary: "var(--text-color-emerald-400)", // emerald-400
  textAlertPrimary: "var(--text-color-amber-400)", // amber-400
  textDangerPrimary: "var(--text-color-red-400)", // red-400
  textInfoPrimary: "var(--text-color-blue-400)", // blue-400
  successBackground: "rgba(52,211,153,0.12)",
  alertBackground: "rgba(251,191,36,0.16)",
  dangerBackground: "rgba(248,113,113,0.12)",
  infoBackground: "rgba(96,165,250,0.12)",
  borderSuccessEmphasis: "#34d399",
  borderAlertEmphasis: "#fbbf24",
  borderDangerEmphasis: "#f87171",
  borderInfoEmphasis: "#60a5fa",

  // ── Borders — flat design, no outlines (depth comes from tonal layering;
  //    keep only the brand "selected" indicator) ───────────────────────────
  borderDefault: "transparent",
  borderInteractive: "transparent",
  borderInteractiveEmphasis: "transparent",
  borderAccent: "transparent",
  borderAccentEmphasis: "transparent",
  borderInteractiveSelected: "#00bbff",

  // ── Chat ────────────────────────────────────────────────────────────────
  chatUserResponseBg: overlay(8),
  chatUserResponseText: "var(--text-color-zinc-100)",

  // ── Typography (GAIA fonts via next/font CSS variables) ──────────────────
  fontBody: "var(--font-inter), Inter, sans-serif",
  fontHeading: "var(--font-inter), Inter, sans-serif",
  fontLabel: "var(--font-inter), Inter, sans-serif",
  fontNumbers: "var(--font-inter), Inter, sans-serif",
  fontCode:
    "var(--font-geist-mono), ui-monospace, SFMono-Regular, Menlo, monospace",

  // ── Spacing (tightened toward GAIA's p-4 / gap-3 — react-ui defaults run
  //    roomier: Card padding = space-l, Card gap = space-xl) ────────────────
  spaceM: "10px",
  spaceML: "12px",
  spaceL: "16px", // Card padding → GAIA p-4
  spaceXl: "14px", // Card content gap → tighter than the 24px default
  space2xl: "28px",

  // ── Radius — slightly rounder per GAIA's design language ─────────────────
  radiusS: "8px", // chips (Tag sm)
  radiusM: "12px", // chips (Tag md), small controls
  radiusL: "12px", // buttons / inputs
  radiusXl: "14px",
  radius2xl: "16px",
  radius3xl: "20px", // cards (react-ui Card uses radius-3xl)

  // ── Shadows — flat cards; keep large shadows only for true overlays ──────
  shadow0: "none",
  shadowS: "none",
  shadowM: "none",
  shadowL: "none",
});

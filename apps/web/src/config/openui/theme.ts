// Import from the ThemeProvider subpath, not the package barrel. The barrel
// (@openuidev/react-ui) statically pulls in recharts, react-markdown,
// react-syntax-highlighter and react-day-picker (~1.5-2 MB), which then land on
// EVERY route via RootProviders — including the desktop login screen. The
// subpath re-exports createTheme + ThemeProvider with none of that weight.
import { createTheme } from "@openuidev/react-ui/ThemeProvider";

/**
 * GAIA OpenUI theme.
 *
 * Maps `@openuidev/react-ui`'s `--openui-*` tokens onto GAIA's design system
 * (DESIGN.md), applied via `<ThemeProvider mode="dark" darkTheme={gaiaOpenUITheme}>`.
 * Verified against the library CSS: `foreground`→Card "card",
 * `sunk`→Card "sunk", `textNeutral*`→ink roles, `radius3xl`(Card)=16px=GAIA `rounded-2xl`.
 */

/**
 * GAIA's chart palette (DESIGN.md), the one source for every chart's series colours.
 * react-ui themes carry none, so the chart components pass it as customPalette.
 */
export const CHART_PALETTE = [
  "var(--color-accent)",
  "var(--color-tag-green)",
  "var(--color-tag-blue)",
  "var(--color-tag-pink)",
  "var(--color-tag-orange)",
];
/** The pie and radial variant of CHART_PALETTE, as documented in DESIGN.md. */
export const PIE_PALETTE = [
  "var(--color-accent)",
  "var(--color-tag-green)",
  "var(--color-tag-blue)",
  "var(--color-tag-violet)",
  "var(--color-tag-pink)",
];

/** A translucent step over whatever is behind it: white in dark, ink in light. */
const overlay = (percent: number) =>
  `color-mix(in srgb, var(--color-ink-strong) ${percent}%, transparent)`;

export const gaiaOpenUITheme = createTheme({
  // ── Surfaces ────────────────────────────────────────────────────────────
  background: "var(--color-panel)",
  foreground: "var(--color-card)", // Card "card" surface (outer)
  popoverBackground: "var(--color-card)",
  sunk: "var(--color-inset)", // Card "sunk" well (nested)
  sunkLight: overlay(2),
  sunkDeep: overlay(8),
  elevatedLight: overlay(4),
  elevated: overlay(6),
  elevatedStrong: overlay(12),
  elevatedIntense: overlay(24),
  overlay: "color-mix(in srgb, var(--color-scrim) 60%, transparent)",

  // ── Text ────────────────────────────────────────────────────────────────
  textNeutralPrimary: "var(--color-ink)",
  textNeutralSecondary: "var(--color-ink-muted)",
  textNeutralTertiary: "var(--color-ink-faint)",
  textNeutralLink: "var(--text-color-accent)",
  textBrand: "var(--text-color-accent)",
  textAccentPrimary: "var(--color-accent-foreground)",

  // ── Brand / interactive ─────────────────────────────────────────────────
  interactiveAccentDefault: "var(--color-accent)",
  interactiveAccentHover: "var(--accent-hover)",
  interactiveAccentPressed:
    "color-mix(in srgb, var(--color-accent) 88%, var(--color-scrim))",
  interactiveAccentDisabled:
    "color-mix(in srgb, var(--color-accent) 40%, transparent)",

  // ── Status (text + tinted backgrounds + emphasis borders) ───────────────
  textSuccessPrimary: "var(--text-color-success)",
  textAlertPrimary: "var(--text-color-warning)",
  textDangerPrimary: "var(--text-color-danger)",
  textInfoPrimary: "var(--text-color-tag-blue)",
  successBackground: "var(--color-success-soft)",
  alertBackground: "var(--color-warning-soft)",
  dangerBackground: "var(--color-danger-soft)",
  infoBackground: "var(--color-tag-blue-soft)",
  borderSuccessEmphasis: "var(--color-success)",
  borderAlertEmphasis: "var(--color-warning)",
  borderDangerEmphasis: "var(--color-danger)",
  borderInfoEmphasis: "var(--color-tag-blue)",

  // ── Borders — flat design, no outlines (depth comes from tonal layering;
  //    keep only the brand "selected" indicator) ───────────────────────────
  borderDefault: "transparent",
  borderInteractive: "transparent",
  borderInteractiveEmphasis: "transparent",
  borderAccent: "transparent",
  borderAccentEmphasis: "transparent",
  borderInteractiveSelected: "var(--color-accent)",

  // ── Chat ────────────────────────────────────────────────────────────────
  chatUserResponseBg: overlay(8),
  chatUserResponseText: "var(--color-ink)",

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

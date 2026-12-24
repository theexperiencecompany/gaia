import type { GraphThemeColors } from "@supermemory/memory-graph";

export const MAX_MEMORY_LENGTH = 500;

export const JOURNAL_RANGE_DAYS = 14;

/** The colour role each part of the memory graph takes; it draws on a canvas, so MemoryGraphView resolves them. */
export const MEMORY_GRAPH_ROLES = {
  bg: "page",
  docFill: "card",
  docStroke: "line-strong",
  docInnerFill: "inset",
  memFill: "control",
  memFillHover: "control-hover",
  memStrokeDefault: "control-hover",
  accent: "accent",
  textPrimary: "ink-strong",
  textSecondary: "ink-muted",
  textMuted: "ink-faint",
  edgeDerives: "line-strong",
  edgeUpdates: "accent",
  edgeExtends: "ink-faint",
  memBorderForgotten: "danger",
  memBorderExpiring: "warning",
  memBorderRecent: "accent",
  glowColor: "accent",
  iconColor: "ink-muted",
  popoverBg: "panel",
  popoverBorder: "line",
  popoverTextPrimary: "ink-strong",
  popoverTextSecondary: "ink-muted",
  popoverTextMuted: "ink-faint",
  controlBg: "panel",
  controlBorder: "line",
} as const satisfies Partial<Record<keyof GraphThemeColors, string>>;

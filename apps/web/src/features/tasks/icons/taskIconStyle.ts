import type { WhenKind } from "@/features/tasks/model/taskModel.types";

/**
 * Vibrant swatches computed in OKLCH (uniform lightness/chroma, evenly spaced
 * hues, gamut-mapped to sRGB) so every color reads equally bright on dark UI.
 */
export const TASK_ICON_COLORS = [
  "#ff726b", // coral
  "#f68001", // orange
  "#eebe0c", // gold
  "#5fbf49", // green
  "#0ebfa0", // teal
  "#09b7dc", // cyan
  "#72a3fe", // blue
  "#ad8dfe", // violet
  "#e175d9", // magenta
  "#fb6ca0", // pink
] as const;

export const DEFAULT_TASK_ICON_COLOR = TASK_ICON_COLORS[6]; // blue

/** A task's colour until it is given one, by what starts it. */
export const WHEN_COLORS: Record<WhenKind, string> = {
  anytime: TASK_ICON_COLORS[6], // blue
  at: TASK_ICON_COLORS[3], // green
  schedule: TASK_ICON_COLORS[6], // blue
  event: TASK_ICON_COLORS[1], // orange
  watch: TASK_ICON_COLORS[7], // violet
  follow: TASK_ICON_COLORS[4], // teal
};

/** The size UnifiedWorkflowCard draws its custom icon at. */
export const TEMPLATE_CARD_ICON_SIZE = 25;

/** Server-rendered icons are keyed by slug and color, since the color is baked into the markup. */
export function taskIconKey(
  icon: string,
  iconColor: string | null | undefined,
): string {
  return `${icon}|${iconColor ?? ""}`;
}

import { surfaceVariants } from "@shared/cards/surface";

// Shared surface for every "steps" card (tabbed Steps/History panel, read-only
// previews) so they never drift in background/radius. `lg:h-full` (not
// `h-full`) so a vertically stacked layout grows to content and the page scrolls.
export const STEPS_CARD_SURFACE = surfaceVariants({
  tone: "panel",
  className: "flex min-h-0 w-full flex-col overflow-hidden lg:h-full",
});

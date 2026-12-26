import {
  USAGE_DANGER_THRESHOLD,
  USAGE_WARN_THRESHOLD,
} from "@gaia/shared/constants/usage";
import type { Colors } from "@/ui/theme";

/** Blue while there is room, amber near the limit, red at it. */
export function usageColor(percent: number, colors: Colors): string {
  if (percent >= USAGE_DANGER_THRESHOLD) return colors.danger;
  return percent >= USAGE_WARN_THRESHOLD ? colors.warning : colors.accent;
}

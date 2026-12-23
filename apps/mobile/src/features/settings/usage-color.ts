import {
  USAGE_DANGER_THRESHOLD,
  USAGE_WARN_THRESHOLD,
} from "@gaia/shared/constants/usage";
import { colors } from "@/ui/theme";

/** Blue while there is room, amber near the limit, red at it. */
export function usageColor(percent: number): string {
  if (percent >= USAGE_DANGER_THRESHOLD) return colors.danger;
  return percent >= USAGE_WARN_THRESHOLD ? "#ffb224" : colors.accent;
}

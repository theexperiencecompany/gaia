import { useEffect } from "react";
import { LIGHT_MODE_FLAG } from "@/features/settings/constants";
import { useFeatureFlags } from "@/features/settings/hooks/useFeatureFlags";
import { setTheme } from "@/lib/theme/theme";

/** Follow the light mode beta: the user's switch, on every device, and the kill switch that puts everyone back on dark. */
export function useLightModeSync(): void {
  const { features } = useFeatureFlags();
  const enabled = features.find((f) => f.key === LIGHT_MODE_FLAG)?.enabled;

  useEffect(() => {
    if (enabled !== undefined) setTheme(enabled ? "light" : "dark");
  }, [enabled]);
}

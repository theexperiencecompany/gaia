import { isLiquidGlassAvailable } from "expo-glass-effect";
import { Platform } from "react-native";
import { Easing, withDelay, withTiming } from "react-native-reanimated";

function detectLiquidGlass(): boolean {
  if (Platform.OS !== "ios") return false;
  try {
    return isLiquidGlassAvailable();
  } catch {
    return false;
  }
}

/** True on iOS 26+ where the native Liquid Glass effect is available. */
export const liquidGlassAvailable = detectLiquidGlass();

/** Glass stays unseen for a third of its fade, then comes fast. Fitted to a recorded iPhone. */
const GLASS_COMES = Easing.bezier(0.8, 0, 0.45, 1);
/** However long its fade, glass is gone after this. From the same recording. */
const GLASS_GOES_MS = 40;

/** Glass starts on the first frame drawn after the tap, up to two frames after this would. */
const GLASS_LATE_MS = 33;

/** Shows or hides what is on glass in step with glass that is animated for this long. */
export function withGlass(isShown: boolean, duration: number): number {
  if (duration === 0) return isShown ? 1 : 0;
  if (!isShown) return withTiming(0, { duration: GLASS_GOES_MS });
  return withDelay(
    GLASS_LATE_MS,
    withTiming(1, { duration, easing: GLASS_COMES }),
  );
}

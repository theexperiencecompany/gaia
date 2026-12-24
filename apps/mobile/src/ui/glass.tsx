import { BlurView } from "expo-blur";
import {
  type GlassEffectStyleConfig,
  GlassView,
  isLiquidGlassAvailable,
} from "expo-glass-effect";
import type { ReactNode } from "react";
import {
  Platform,
  type StyleProp,
  type ViewProps,
  type ViewStyle,
} from "react-native";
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

export interface GlassSurfaceProps extends ViewProps {
  children?: ReactNode;
  style?: StyleProp<ViewStyle>;
  /** Glass comes and goes by its style: under a low opacity iOS never draws it. */
  glassStyle?: "regular" | "clear" | "none" | GlassEffectStyleConfig;
  tintColor?: string;
  interactive?: boolean;
  /** Blur fallback tint used before iOS 26. */
  fallbackColor?: string;
}

/**
 * Native Liquid Glass surface on iOS 26+, with a frosted BlurView fallback on
 * older systems. Both clip to the style's borderRadius.
 */
export function GlassSurface({
  children,
  style,
  glassStyle = "regular",
  tintColor,
  interactive = false,
  fallbackColor = "rgba(39,39,42,0.82)",
  ...rest
}: GlassSurfaceProps) {
  if (liquidGlassAvailable) {
    return (
      <GlassView
        glassEffectStyle={glassStyle}
        tintColor={tintColor}
        isInteractive={interactive}
        colorScheme="dark"
        style={style}
        {...rest}
      >
        {children}
      </GlassView>
    );
  }
  return (
    <BlurView
      intensity={55}
      tint="dark"
      style={[{ backgroundColor: fallbackColor, overflow: "hidden" }, style]}
      {...rest}
    >
      {children}
    </BlurView>
  );
}

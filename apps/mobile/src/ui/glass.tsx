import { BlurView } from "expo-blur";
import {
  GlassContainer,
  GlassView,
  isLiquidGlassAvailable,
} from "expo-glass-effect";
import type { ReactNode } from "react";
import {
  Platform,
  type StyleProp,
  View,
  type ViewProps,
  type ViewStyle,
} from "react-native";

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

export interface GlassSurfaceProps extends ViewProps {
  children?: ReactNode;
  style?: StyleProp<ViewStyle>;
  glassStyle?: "regular" | "clear" | "none";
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

/** How near two pieces of glass must be to flow into one shape, in points. */
const MERGE_DISTANCE = 12;

/** Glass surfaces drawn as one: where they touch there is no seam and no second layer. */
export function GlassGroup({ children }: { children: ReactNode }) {
  return liquidGlassAvailable ? (
    <GlassContainer spacing={MERGE_DISTANCE}>{children}</GlassContainer>
  ) : (
    <View>{children}</View>
  );
}

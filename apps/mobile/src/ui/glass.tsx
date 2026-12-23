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

function detectLiquidGlass(): boolean {
  if (Platform.OS !== "ios") return false;
  try {
    return isLiquidGlassAvailable();
  } catch {
    return false;
  }
}

/** True on iOS 26+ where the native Liquid Glass effect is available. */
const liquidGlassAvailable = detectLiquidGlass();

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
  const kind = typeof glassStyle === "string" ? glassStyle : glassStyle.style;
  const isNone = kind === "none";
  return (
    <BlurView
      intensity={isNone ? 0 : 55}
      tint="dark"
      style={[
        {
          backgroundColor: isNone ? "transparent" : fallbackColor,
          overflow: "hidden",
        },
        style,
      ]}
      {...rest}
    >
      {children}
    </BlurView>
  );
}

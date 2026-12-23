import { BlurView } from "expo-blur";
import { GlassView, isLiquidGlassAvailable } from "expo-glass-effect";
import type { ReactNode } from "react";
import {
  Platform,
  type StyleProp,
  type ViewProps,
  type ViewStyle,
} from "react-native";
import { useColors, useThemeName } from "@/ui/theme";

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
  fallbackColor,
  ...rest
}: GlassSurfaceProps) {
  const theme = useThemeName();
  const colors = useColors();
  if (liquidGlassAvailable) {
    return (
      <GlassView
        glassEffectStyle={glassStyle}
        tintColor={tintColor}
        isInteractive={interactive}
        colorScheme={theme}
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
      tint={theme}
      style={[
        {
          backgroundColor: fallbackColor ?? colors.glassFallback,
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

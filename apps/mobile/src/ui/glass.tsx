import { BlurView } from "expo-blur";
import { type GlassEffectStyleConfig, GlassView } from "expo-glass-effect";
import type { ReactNode } from "react";
import type { StyleProp, ViewProps, ViewStyle } from "react-native";
import { liquidGlassAvailable } from "./glass-support";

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

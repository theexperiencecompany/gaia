import { useEffect, useState } from "react";
import { AccessibilityInfo, View, type ViewProps } from "react-native";
import { GlassSurface } from "./glass";
import { liquidGlassAvailable } from "./glass-support";

function useReduceTransparency(): boolean {
  const [isReduced, setIsReduced] = useState(false);
  useEffect(() => {
    AccessibilityInfo.isReduceTransparencyEnabled()
      .then(setIsReduced)
      .catch((error: unknown) =>
        console.warn("[glass] could not ask about transparency:", error),
      );
    const listener = AccessibilityInfo.addEventListener(
      "reduceTransparencyChanged",
      setIsReduced,
    );
    return () => listener.remove();
  }, []);
  return isReduced;
}

interface GlassPanelProps extends ViewProps {
  /** Its colour where there is no glass: an older system, or someone who turned transparency down. */
  solid: string;
}

/** The system's own glass for something that floats over what scrolls, and a plain colour without it. */
export function GlassPanel({ solid, style, ...rest }: GlassPanelProps) {
  const isReduced = useReduceTransparency();
  if (!liquidGlassAvailable || isReduced)
    return <View {...rest} style={[style, { backgroundColor: solid }]} />;
  return <GlassSurface {...rest} interactive style={style} />;
}

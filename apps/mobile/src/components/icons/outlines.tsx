import outlineData from "@shared/ts/src/icons/icon-outlines.generated.json";
import type { ComponentType } from "react";
import Svg, { Path } from "react-native-svg";

export interface OutlineIconProps {
  size: number;
  color: string;
}

export type OutlineIcon = ComponentType<OutlineIconProps>;

/** The icon of the same name in lines, for one that fills when it is picked. */
export function outlineIcon(name: keyof typeof outlineData): OutlineIcon {
  const { viewBox, lines } = outlineData[name];
  // biome-ignore lint/correctness/noComponentHookFactories: icon factory; one component per SVG path set, created once at module load
  return function Outline({ size, color }: OutlineIconProps) {
    return (
      <Svg width={size} height={size} viewBox={viewBox} fill="none">
        {lines.map(({ d, width }) => (
          <Path
            key={d}
            d={d}
            stroke={color}
            strokeWidth={width}
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        ))}
      </Svg>
    );
  };
}

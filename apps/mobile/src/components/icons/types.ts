import type React from "react";

export interface IconProps {
  size?: number;
  width?: number;
  height?: number;
  color?: string;
  /** Web's icons take it beside color; the path data here is always filled with color. */
  fill?: string;
  strokeWidth?: number;
  style?: object;
  className?: string;
}

export type GaiaIconComponent = React.ComponentType<IconProps>;
export type AnyIcon = GaiaIconComponent;

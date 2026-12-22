import type React from "react";

export interface IconProps {
  size?: number;
  width?: number;
  height?: number;
  color?: string;
  strokeWidth?: number;
  style?: object;
  className?: string;
}

export type GaiaIconComponent = React.ComponentType<IconProps>;
export type AnyIcon = GaiaIconComponent;

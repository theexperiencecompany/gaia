/** The phone half of `@card-kit/svg`: web's svg props, with size and `currentColor` taken from classes. */

import type { ReactNode } from "react";
import NativeSvg, { Path, type SvgProps } from "react-native-svg";
import { useResolveClassNames } from "uniwind";
import { cn } from "@/lib/utils";
import { useIconColor } from "./icon-color";
import { useInheritedTextStyle } from "./text-style";

export interface IconProps
  extends Omit<SvgProps, "className" | "children" | "style"> {
  className?: string;
  children?: ReactNode;
}

export function Svg({ className, width, height, color, ...props }: IconProps) {
  const inherited = useInheritedTextStyle();
  const classes = cn("text-ink-strong", inherited, className);
  const style = useResolveClassNames(classes);
  const ownColor = useIconColor(classes);
  const transform = style.transform
    ? { transform: style.transform }
    : undefined;
  return (
    <NativeSvg
      {...props}
      width={(style.width as SvgProps["width"]) ?? width}
      height={(style.height as SvgProps["height"]) ?? height}
      color={color && color !== "currentColor" ? color : ownColor}
      style={transform}
    />
  );
}

export { Path };

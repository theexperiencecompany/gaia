/** The phone half of `@card-kit/svg`: web's svg props, with size and `currentColor` taken from classes. */

import { type ReactNode, useMemo } from "react";
import NativeSvg, { Path, type SvgProps } from "react-native-svg";
import { useResolveClassNames } from "uniwind";
import { cn } from "@/lib/utils";
import { useInheritedTextStyle } from "./text-style";

export interface IconProps
  extends Omit<SvgProps, "className" | "children" | "style"> {
  className?: string;
  children?: ReactNode;
}

export function Svg({ className, width, height, color, ...props }: IconProps) {
  const inherited = useInheritedTextStyle();
  const style = useResolveClassNames(cn("text-white", inherited, className));
  const transform = useMemo(
    () => (style.transform ? { transform: style.transform } : undefined),
    [style.transform],
  );
  return (
    <NativeSvg
      {...props}
      width={(style.width as SvgProps["width"]) ?? width}
      height={(style.height as SvgProps["height"]) ?? height}
      color={color && color !== "currentColor" ? color : style.color}
      style={transform}
    />
  );
}

export { Path };

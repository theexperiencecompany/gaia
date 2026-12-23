import type { AnyIcon, IconProps } from "./types";

interface AppIconProps extends IconProps {
  icon: AnyIcon;
}

/** Renders any GAIA icon component with size + color props. */
export function AppIcon({ icon, ...props }: AppIconProps) {
  const Icon = icon;
  return <Icon {...props} />;
}

import { Avatar } from "@heroui/react";

import { avatarVariants } from "@/components/shared/controlVariants";

interface AppLogoProps {
  name: string;
  logoUri: string | null;
  size?: "sm" | "md" | "lg";
}

export function AppLogo({
  name,
  logoUri,
  size = "md",
}: Readonly<AppLogoProps>) {
  return (
    <Avatar
      size={size}
      className={avatarVariants({ look: "tile", className: "shrink-0" })}
    >
      {logoUri && <Avatar.Image src={logoUri} alt="" />}
      <Avatar.Fallback>{name.charAt(0).toUpperCase()}</Avatar.Fallback>
    </Avatar>
  );
}

import { Avatar } from "@heroui/react";

interface AppLogoProps {
  name: string;
  logoUri: string | null;
  size?: "sm" | "md" | "lg";
}

export function AppLogo({ name, logoUri, size = "md" }: AppLogoProps) {
  return (
    <Avatar size={size} className="shrink-0 rounded-xl bg-zinc-900">
      {logoUri && <Avatar.Image src={logoUri} alt={name} />}
      <Avatar.Fallback>{name.charAt(0).toUpperCase()}</Avatar.Fallback>
    </Avatar>
  );
}

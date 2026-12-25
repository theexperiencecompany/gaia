import { resolveToolIcon } from "@gaia/shared/icons";
import { getGaiaIcon, PackageOpenIcon, ToolsIcon } from "@icons";
import { Image } from "expo-image";
import { useState } from "react";
import { View } from "react-native";
import { cn } from "@/lib/utils";
import { useLogoLook } from "@/ui/logo-look";

/** Logos are files on the live website, whichever server the app talks to. */
const LOGO_ORIGIN = "https://heygaia.io";

function Logo({ src, size }: { src: string; size: number }) {
  const [hasFailed, setHasFailed] = useState(false);
  const { tintColor, edge } = useLogoLook(src);
  if (hasFailed)
    return <PackageOpenIcon size={size} className="text-ink-muted" />;
  return (
    <Image
      source={{ uri: src.startsWith("/") ? `${LOGO_ORIGIN}${src}` : src }}
      style={[{ width: size, height: size, borderRadius: size * 0.18 }, edge]}
      tintColor={tintColor}
      contentFit="contain"
      onError={() => setHasFailed(true)}
    />
  );
}

interface ToolIconProps {
  size?: number;
  showBackground?: boolean;
}

/** The phone's drawing of a tool's icon; which one it is comes from the shared resolveToolIcon. */
export function getToolCategoryIcon(
  category: string,
  { size = 16, showBackground = true }: ToolIconProps = {},
  iconUrl?: string | null,
) {
  const icon = resolveToolIcon(category, iconUrl);
  if (!icon) return null;
  const Glyph = getGaiaIcon(icon.glyph) ?? ToolsIcon;
  const drawn = icon.src ? (
    <Logo src={icon.src} size={size} />
  ) : (
    <Glyph size={size} className={icon.iconColor} />
  );
  if (!showBackground) return drawn;
  return (
    // The tints are see-through: on their own, stacked tiles would show one another.
    <View className="rounded-lg bg-page">
      <View className={cn("rounded-lg p-1", icon.bgColor)}>{drawn}</View>
    </View>
  );
}

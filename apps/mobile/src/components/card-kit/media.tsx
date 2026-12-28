import { Image as ExpoImage } from "expo-image";
import { useState } from "react";
import { useResolveClassNames } from "uniwind";
import { fileSource } from "@/lib/api";
import { BUILT_IN_IMAGES } from "@/lib/channel-images";
import { webUrl } from "@/lib/constants";
import { cn } from "@/lib/utils";
import { useLogoLook } from "@/ui/logo-look";
import { Box } from "./elements";

interface PictureProps {
  src: string;
  alt: string;
  width: number;
  height: number;
  title?: string;
  className?: string;
  onLoad?: () => void;
  onError?: () => void;
}

/** As on web, the classes size it and the width and height give only its shape. */
export function Picture({
  src,
  alt,
  width,
  height,
  className,
  onLoad,
  onError,
}: PictureProps) {
  const style = useResolveClassNames(className ?? "");
  const { tintColor, edge } = useLogoLook(src);
  const isWebAsset = src.startsWith("/") && !src.startsWith("/api/");
  // "h-auto" resolves to "auto", which is no height at all to a phone's image.
  const hasSize =
    style.width !== undefined &&
    style.height !== undefined &&
    style.height !== "auto";
  return (
    <ExpoImage
      source={
        BUILT_IN_IMAGES.get(src) ?? (isWebAsset ? webUrl(src) : fileSource(src))
      }
      accessibilityLabel={alt}
      contentFit={className?.includes("object-cover") ? "cover" : "contain"}
      style={[
        style.width === undefined && style.height === undefined && { width },
        !hasSize && { aspectRatio: width / height },
        style,
        edge,
      ]}
      tintColor={tintColor}
      onLoad={onLoad}
      onError={onError}
    />
  );
}

interface AvatarProps {
  src?: string | null;
  name: string;
  /** Sizes the circle and, with a text- class, its initial. */
  className: string;
}

/** A person's photo, or their initial until it loads. */
export function Avatar({ src, name, className }: AvatarProps) {
  const [isLoaded, setIsLoaded] = useState(false);
  return (
    <Box
      className={cn(
        "flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-accent/10 font-semibold text-accent",
        className,
      )}
    >
      {!isLoaded && (name[0]?.toUpperCase() || "?")}
      {src ? (
        <ExpoImage
          source={fileSource(src)}
          accessibilityLabel={name}
          contentFit="cover"
          style={{ position: "absolute", inset: 0 }}
          onLoad={() => setIsLoaded(true)}
        />
      ) : null}
    </Box>
  );
}

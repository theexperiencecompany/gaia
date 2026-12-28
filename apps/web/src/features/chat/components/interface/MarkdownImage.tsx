import { Image01Icon } from "@icons";
import Image from "next/image";
import { type ComponentProps, useState } from "react";
import type { ExtraProps } from "streamdown";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useWindowOrigin } from "@/hooks/ui/useWindowOrigin";
import { isTrustedImage } from "@/lib/trusted-image";
import { useImageDialog } from "@/stores/uiStore";

interface MarkdownImageProps
  extends Pick<ComponentProps<"img">, "src" | "alt">,
    ExtraProps {}

/** An image in a message: GAIA's own shows at once, any other only when the user asks its host for it. */
export function MarkdownImage({ src, alt }: Readonly<MarkdownImageProps>) {
  const { openDialog } = useImageDialog();
  const siteOrigin = useWindowOrigin();
  const [requestedSrc, setRequestedSrc] = useState<string | null>(null);

  // Markdown sources are always strings, and the server render has no origin to judge them by.
  if (typeof src !== "string" || !siteOrigin) return null;
  if (!URL.canParse(src, siteOrigin)) return null;

  const url = new URL(src, siteOrigin);
  if (requestedSrc !== src && !isTrustedImage(url, siteOrigin)) {
    return (
      <GaiaButton
        size="sm"
        variant="default-soft"
        onPress={() => setRequestedSrc(src)}
      >
        <Image01Icon className="size-4" />
        Load image from {url.host || url.protocol}
      </GaiaButton>
    );
  }

  return (
    <Image
      width={500}
      height={500}
      alt={alt || "image"}
      className="mx-auto my-4 cursor-pointer rounded-xl bg-inset object-contain transition hover:opacity-80"
      src={src}
      onClick={() => openDialog(src)}
      unoptimized
    />
  );
}

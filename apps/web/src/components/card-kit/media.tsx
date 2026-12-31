"use client";

import Image from "next/image";
import { useState } from "react";
import { cn } from "@/lib/utils";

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

/** An image from the app itself (a path) or from any host, which next/image cannot be told of in advance. */
export function Picture({ src, ...props }: Readonly<PictureProps>) {
  return <Image src={src} unoptimized={!src.startsWith("/")} {...props} />;
}

interface AvatarProps {
  src?: string | null;
  name: string;
  /** Sizes the circle and, with a text- class, its initial. */
  className: string;
}

/** A person's photo, or their initial until it loads. */
export function Avatar({ src, name, className }: Readonly<AvatarProps>) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const [loadedSrc, setLoadedSrc] = useState<string | null>(null);
  const showImage = Boolean(src) && failedSrc !== src;
  const isLoaded = showImage && loadedSrc === src;

  return (
    <span
      className={cn(
        "relative inline-flex shrink-0 overflow-hidden rounded-full",
        className,
      )}
    >
      {!isLoaded && (
        <span className="flex h-full w-full items-center justify-center bg-accent-soft font-semibold text-accent">
          {name[0]?.toUpperCase() || "?"}
        </span>
      )}
      {showImage && src && (
        <Image
          src={src}
          alt={name}
          fill
          unoptimized
          sizes="40px"
          onLoad={() => setLoadedSrc(src)}
          onError={() => setFailedSrc(src)}
          className={cn("object-cover", !isLoaded && "opacity-0")}
        />
      )}
    </span>
  );
}

"use client";

import Image from "next/image";
import * as React from "react";

import { cn } from "@/lib/utils";

const AvatarStatusContext = React.createContext<{
  loadedSrc: string | null;
  setLoadedSrc: (src: string | null) => void;
}>({
  loadedSrc: null,
  setLoadedSrc: () => undefined,
});

function Avatar({
  className,
  ...props
}: Readonly<React.ComponentProps<"span">>) {
  const [loadedSrc, setLoadedSrc] = React.useState<string | null>(null);
  const value = React.useMemo(() => ({ loadedSrc, setLoadedSrc }), [loadedSrc]);
  return (
    <AvatarStatusContext.Provider value={value}>
      <span
        data-slot="avatar"
        className={cn(
          "relative flex size-8 shrink-0 overflow-hidden rounded-full",
          className,
        )}
        {...props}
      />
    </AvatarStatusContext.Provider>
  );
}

interface AvatarImageProps {
  src?: string;
  alt?: string;
  className?: string;
  onLoad?: React.ReactEventHandler<HTMLImageElement>;
  onError?: React.ReactEventHandler<HTMLImageElement>;
}

function AvatarImage({
  className,
  src,
  alt = "",
  onLoad,
  onError,
}: Readonly<AvatarImageProps>) {
  const { loadedSrc, setLoadedSrc } = React.useContext(AvatarStatusContext);
  const [erroredSrc, setErroredSrc] = React.useState<string | null>(null);

  React.useEffect(() => {
    return () => {
      setLoadedSrc(null);
    };
  }, [src, setLoadedSrc]);

  if (!src || erroredSrc === src) return null;

  const isLoaded = loadedSrc === src;

  return (
    <Image
      data-slot="avatar-image"
      src={src}
      alt={alt}
      fill
      unoptimized
      sizes="40px"
      onLoad={(e) => {
        setLoadedSrc(src);
        onLoad?.(e);
      }}
      onError={(e) => {
        setLoadedSrc(null);
        setErroredSrc(src);
        onError?.(e);
      }}
      className={cn(
        "aspect-square size-full object-cover",
        !isLoaded && "opacity-0",
        className,
      )}
    />
  );
}

function AvatarFallback({
  className,
  ...props
}: Readonly<React.ComponentProps<"span">>) {
  const { loadedSrc } = React.useContext(AvatarStatusContext);
  if (loadedSrc) return null;
  return (
    <span
      data-slot="avatar-fallback"
      className={cn(
        "bg-tint flex size-full items-center justify-center rounded-full",
        className,
      )}
      {...props}
    />
  );
}

export { Avatar, AvatarFallback, AvatarImage };

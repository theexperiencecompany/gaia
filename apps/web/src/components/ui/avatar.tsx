"use client";

import Image from "next/image";
import * as React from "react";

import { cn } from "@/lib/utils";

const AvatarStatusContext = React.createContext<{
  loaded: boolean;
  setLoaded: (loaded: boolean) => void;
}>({
  loaded: false,
  setLoaded: () => undefined,
});

function Avatar({ className, ...props }: React.ComponentProps<"span">) {
  const [loaded, setLoaded] = React.useState(false);
  const value = React.useMemo(() => ({ loaded, setLoaded }), [loaded]);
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
  src?: string | undefined;
  alt?: string | undefined;
  className?: string | undefined;
  onLoad?: React.ReactEventHandler<HTMLImageElement> | undefined;
  onError?: React.ReactEventHandler<HTMLImageElement> | undefined;
}

function AvatarImage({
  className,
  src,
  alt = "",
  onLoad,
  onError,
}: AvatarImageProps) {
  const { setLoaded } = React.useContext(AvatarStatusContext);
  const [erroredSrc, setErroredSrc] = React.useState<string | null>(null);

  if (!src || erroredSrc === src) return null;

  return (
    <Image
      data-slot="avatar-image"
      src={src}
      alt={alt}
      fill
      unoptimized
      sizes="40px"
      onLoad={(e) => {
        setLoaded(true);
        onLoad?.(e);
      }}
      onError={(e) => {
        setLoaded(false);
        setErroredSrc(src);
        onError?.(e);
      }}
      className={cn("aspect-square size-full object-cover", className)}
    />
  );
}

function AvatarFallback({ className, ...props }: React.ComponentProps<"span">) {
  const { loaded } = React.useContext(AvatarStatusContext);
  if (loaded) return null;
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

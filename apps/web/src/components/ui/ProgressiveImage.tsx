import NextImage from "next/image";
import { useState } from "react";

interface ProgressiveImageProps {
  webpSrc: string;
  /** A sharper PNG faded in over the webp once loaded; omit to ship the webp alone. */
  pngSrc?: string;
  alt: string;
  className?: string;
  shouldHaveInitialFade?: boolean;
  priority?: boolean;
  sizes?: string | null;
  width?: number;
  height?: number;
  quality?: number;
}

/**
 * Progressive image component that loads a WEBP version first for fast initial render,
 * then overlays a higher quality PNG version when it loads.
 */
export default function ProgressiveImage({
  webpSrc,
  pngSrc,
  alt,
  className = "object-cover",
  shouldHaveInitialFade = false,
  priority = true,
  sizes = "100vw",
  width = 1920,
  height = 1080,
  quality,
}: Readonly<ProgressiveImageProps>) {
  const [initialLoaded, setInitialLoaded] = useState(false);
  const [loaded, setLoaded] = useState(false);

  return (
    <div className="relative h-full w-full">
      {/* Base WEBP visible immediately */}
      <NextImage
        src={webpSrc}
        alt={alt && `${alt} webp`}
        width={width}
        height={height}
        quality={quality}
        priority={priority}
        fetchPriority={priority ? "high" : undefined}
        sizes={sizes ?? undefined}
        onLoad={() => setInitialLoaded(true)}
        style={{ width: "100%", height: "100%", objectFit: "cover" }}
        className={`${className} transition duration-200 ${initialLoaded || !shouldHaveInitialFade ? "opacity-100" : "opacity-0"}`}
      />

      {/* Higher-quality PNG fades in AFTER the webp. It is always lazy + low
          priority so it never competes with the LCP image (the webp) for
          bandwidth — even on priority heroes. It repeats the webp's picture,
          so assistive tech skips it. */}
      {pngSrc && (
        <NextImage
          src={pngSrc}
          alt=""
          aria-hidden="true"
          width={width}
          height={height}
          quality={quality}
          sizes={sizes ?? undefined}
          loading="lazy"
          fetchPriority="low"
          onLoad={() => setLoaded(true)}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
            position: "absolute",
            top: 0,
            left: 0,
          }}
          className={`${className} transition-opacity ${loaded ? "opacity-100" : "opacity-0"}`}
        />
      )}
    </div>
  );
}

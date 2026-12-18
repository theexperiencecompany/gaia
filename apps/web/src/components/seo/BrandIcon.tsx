import Image from "next/image";
import { cn } from "@/lib/utils";
import { resolveBrandIconSrc } from "./brandIconSrc";

interface BrandIconProps {
  readonly name: string;
  readonly domain?: string;
  readonly slug?: string;
  readonly size?: number;
  readonly loading?: "eager" | "lazy";
  readonly className?: string;
  /** True when the brand name is already visible next to the icon. */
  readonly decorative?: boolean;
}

/** A brand's logo, resolving local assets first and a missing domain to an initial badge. */
export function BrandIcon({
  name,
  domain,
  slug,
  size = 20,
  loading = "lazy",
  className,
  decorative = false,
}: BrandIconProps) {
  const src = resolveBrandIconSrc({ slug, domain });
  const alt = decorative ? "" : `${name} logo`;

  if (!src) {
    const badgeClassName = cn(
      "inline-flex shrink-0 items-center justify-center rounded-md bg-zinc-700 font-semibold uppercase text-zinc-300",
      className,
    );
    const badgeStyle = {
      width: size,
      height: size,
      fontSize: Math.max(10, Math.round(size * 0.55)),
    };
    const initial = name.trim().charAt(0);

    if (decorative) {
      return (
        <span aria-hidden="true" className={badgeClassName} style={badgeStyle}>
          {initial}
        </span>
      );
    }

    return (
      <span
        role="img"
        aria-label={alt}
        className={badgeClassName}
        style={badgeStyle}
      >
        {initial}
      </span>
    );
  }

  return (
    <Image
      src={src}
      alt={alt}
      width={size}
      height={size}
      loading={loading}
      decoding="async"
      unoptimized
      className={cn("shrink-0 object-contain", className)}
    />
  );
}

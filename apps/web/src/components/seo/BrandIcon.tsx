import Image from "next/image";
import { brandLogoPath } from "@/config/brandLogos";
import { cn } from "@/lib/utils";

/** One corner radius for every brand mark, proportional so a 16px and a 44px logo read as the same shape. */
const BRAND_MARK_SHAPE = "shrink-0 overflow-hidden rounded-app-icon";

interface BrandIconProps {
  readonly name: string;
  readonly slug: string;
  readonly size?: number;
  readonly loading?: "eager" | "lazy";
  readonly className?: string;
  /** True when the brand name is already visible next to the icon. */
  readonly decorative?: boolean;
}

/** A brand's local logo, or its initial when no logo is on file. */
export function BrandIcon({
  name,
  slug,
  size = 20,
  loading = "lazy",
  className,
  decorative = false,
}: BrandIconProps) {
  const src = brandLogoPath(slug);
  const alt = decorative ? "" : `${name} logo`;

  if (!src) {
    return (
      <span
        {...(decorative
          ? { "aria-hidden": true }
          : { role: "img", "aria-label": alt })}
        className={cn(
          BRAND_MARK_SHAPE,
          "inline-flex items-center justify-center bg-control font-semibold uppercase text-ink-body",
          className,
        )}
        style={{
          width: size,
          height: size,
          fontSize: Math.max(10, Math.round(size * 0.55)),
        }}
      >
        {name.trim().charAt(0)}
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
      className={cn(BRAND_MARK_SHAPE, "object-contain", className)}
    />
  );
}

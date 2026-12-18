import Image from "next/image";
import { BRAND_LOGO_PATHS } from "@/config/brandLogos";
import { getIconPath } from "@/config/toolIconConfig";
import { cn } from "@/lib/utils";

const FAVICON_SERVICE = "https://www.google.com/s2/favicons";
const FAVICON_SIZE_PX = 128;

/** Local brand assets for callers that only have a domain (e.g. the tilting logo stack). */
const LOCAL_BRAND_DOMAINS: Readonly<Record<string, string>> = {
  "assistant.google.com": "/images/icons/google.webp",
  "calendar.google.com": "/images/icons/googlecalendar.webp",
  "chat.openai.com": "/images/icons/chatgpt.webp",
  "chatgpt.com": "/images/icons/chatgpt.webp",
  "deepseek.com": "/images/icons/deepseek.png",
  "gemini.google.com": "/images/icons/gemini.webp",
  "height.app": "/images/icons/height.png",
  "notion.so": "/images/icons/notion.webp",
  "openclaw.ai": "/images/icons/openclaw.svg",
  "perplexity.ai": "/images/icons/perplexity.png",
  "poke.com": "/images/icons/poke.webp",
  "ticktick.com": "/images/icons/ticktick.png",
  "town.com": "/images/brands/town.jpg",
};

function hostnameOf(domain: string | undefined): string {
  const value = domain?.trim();
  if (!value) return "";
  try {
    const url = new URL(value.includes("://") ? value : `https://${value}`);
    return url.hostname.toLowerCase().replace(/^www\./, "");
  } catch {
    return "";
  }
}

/** Resolve a brand's icon, preferring a local asset before the favicon service. */
export function resolveBrandIconSrc({
  slug,
  domain,
}: {
  readonly slug?: string;
  readonly domain?: string;
}): string | null {
  const hostname = hostnameOf(domain);
  const catalogPath = slug ? getIconPath(slug) : null;
  const local =
    (slug ? BRAND_LOGO_PATHS[slug] : undefined) ??
    LOCAL_BRAND_DOMAINS[hostname] ??
    (catalogPath?.startsWith("/") ? catalogPath : null);
  if (local) return local;
  return hostname
    ? `${FAVICON_SERVICE}?domain=${hostname}&sz=${FAVICON_SIZE_PX}`
    : null;
}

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

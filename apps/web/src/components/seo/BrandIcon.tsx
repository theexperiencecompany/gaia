import Image from "next/image";
import { getIconPath } from "@/config/toolIconConfig";
import { cn } from "@/lib/utils";

const FAVICON_SERVICE = "https://www.google.com/s2/favicons";
const FAVICON_SIZE_PX = 128;

/** Local brand assets, kept for domains Google's favicon service misses or serves poorly. */
const LOCAL_BRAND_ICONS: Readonly<Record<string, string>> = {
  "airtable.com": "/images/icons/airtable.svg",
  "asana.com": "/images/icons/asana.svg",
  "assistant.google.com": "/images/icons/google.webp",
  "calendar.google.com": "/images/icons/googlecalendar.webp",
  "chat.openai.com": "/images/icons/chatgpt.webp",
  "chatgpt.com": "/images/icons/chatgpt.webp",
  "clickup.com": "/images/icons/clickup.svg",
  "context7.com": "/images/icons/context7.png",
  "deepseek.com": "/images/icons/deepseek.png",
  "docs.google.com": "/images/icons/googledocs.webp",
  "drive.google.com": "/images/icons/googledrive.webp",
  "figma.com": "/images/icons/figma.svg",
  "gemini.google.com": "/images/icons/gemini.webp",
  "github.com": "/images/icons/github.png",
  "gmail.com": "/images/icons/gmail.webp",
  "google.com": "/images/icons/google.webp",
  "height.app": "/images/icons/height.png",
  "hubspot.com": "/images/icons/hubspot.svg",
  "instagram.com": "/images/icons/instagram.svg",
  "instacart.com": "/images/icons/instacart.png",
  "linear.app": "/images/icons/linear.svg",
  "linkedin.com": "/images/icons/linkedin.svg",
  "news.ycombinator.com": "/images/icons/hackernews.png",
  "notion.so": "/images/icons/notion.webp",
  "openclaw.ai": "/images/icons/openclaw.svg",
  "perplexity.ai": "/images/icons/perplexity.png",
  "poke.com": "/images/icons/poke.webp",
  "posthog.com": "/images/icons/posthog.svg",
  "reddit.com": "/images/icons/reddit.svg",
  "slack.com": "/images/icons/slack.svg",
  "ticktick.com": "/images/icons/ticktick.png",
  "todoist.com": "/images/icons/todoist.svg",
  "trello.com": "/images/icons/trello.svg",
  "twitter.com": "/images/icons/x.svg",
  "vercel.com": "/images/icons/vercel.svg",
  "whatsapp.com": "/images/icons/whatsapp.webp",
  "x.com": "/images/icons/x.svg",
  "yelp.com": "/images/icons/yelp.png",
  "zoom.us": "/images/icons/zoom.svg",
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
  const local =
    (slug ? getIconPath(slug) : null) ?? LOCAL_BRAND_ICONS[hostname];
  if (local) return local;
  return hostname
    ? `${FAVICON_SERVICE}?domain=${hostname}&sz=${FAVICON_SIZE_PX}`
    : null;
}

interface BrandIconProps {
  readonly name: string;
  readonly domain?: string;
  /** Prefer the local logo catalog by data slug before the domain favicon. */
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
      className={cn(
        "shrink-0 rounded-md bg-zinc-200 p-px object-contain",
        className,
      )}
    />
  );
}

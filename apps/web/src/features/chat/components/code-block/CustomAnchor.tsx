import { Skeleton, Tooltip } from "@heroui/react";
import { GlobalIcon } from "@icons";
import type { URLResponse } from "@shared/api/generated";
import { toneVariants } from "@shared/cards/tone";
import Image from "next/image";
import { memo, type ReactNode, useEffect, useRef, useState } from "react";
import {
  hairlineVariants,
  overlayVariants,
} from "@/components/shared/controlVariants";
import {
  usePrefetchUrlMetadata,
  useUrlMetadata,
} from "@/features/chat/hooks/useUrlMetadata";
import { useWindowOrigin } from "@/hooks/ui/useWindowOrigin";
import { isAppLink } from "@/lib/url-safety";
import { cn } from "@/lib/utils";

// Link chip styling: the bot bubble is dark, where brand-blue
// `text-accent` reads fine. The user bubble is `#00bbff` (same as
// --color-primary), so we switch to a black-text/translucent-black chip there.
const DARK_BUBBLE_LINK =
  "bg-accent-soft text-accent hover:text-ink-strong hover:underline";
const LIGHT_BUBBLE_LINK =
  "bg-scrim/10 text-on-bright underline hover:bg-scrim/20";

// Global set to track failed image URLs across all instances
const globalFailedUrls = new Set<string>();

const isEmailHref = (href: string) => {
  if (href.startsWith("mailto:")) return true;
  // Linear, non-backtracking email shape check: a single "@" with a "." after
  // it and no whitespace. Avoids the super-linear regex Sonar flags as ReDoS.
  if (/\s/.test(href)) return false;
  const at = href.indexOf("@");
  if (at <= 0 || href.includes("@", at + 1)) return false;
  const dot = href.indexOf(".", at + 1);
  return dot > at + 1 && dot < href.length - 1;
};

const displayHref = (href: string) =>
  href.replace(/^(https?:\/\/|mailto:)/, "");

/** A bare URL would stretch its bubble, so its link ends in an ellipsis. */
const isUnbreakableLabel = (children: ReactNode) =>
  typeof children === "string" &&
  /^(https?:\/\/|mailto:|www\.)\S+$/i.test(children);

/** `undefined` keeps the link in this tab; `_blank` opens it beside the app. */
type LinkTarget = "_blank" | undefined;

/** The link preview as `POST /fetch-url-metadata` returns it. */
type UrlMetadata = URLResponse;

function EmailPreview({
  email,
  name,
  avatar,
  onAvatarError,
}: Readonly<{
  email: string;
  name: string | null;
  avatar: string | null;
  onAvatarError: (url: string) => void;
}>) {
  return (
    <div className="flex w-full items-center gap-3">
      {avatar ? (
        <Image
          width={44}
          height={44}
          alt={name ?? email}
          className="h-11 w-11 shrink-0 rounded-full object-cover"
          src={avatar}
          onError={() => onAvatarError(avatar)}
        />
      ) : (
        <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-control text-lg font-medium text-ink-body">
          {email[0]?.toUpperCase()}
        </div>
      )}
      <div className="min-w-0">
        {name && (
          <div className="truncate text-sm font-medium text-ink-strong">
            {name}
          </div>
        )}
        <a
          className="block truncate text-xs text-ink-muted hover:underline"
          href={`mailto:${email}`}
        >
          {email}
        </a>
      </div>
    </div>
  );
}

function EmailPreviewSkeleton() {
  return (
    <div className="flex w-full items-center gap-3">
      <Skeleton className="h-11 w-11 shrink-0 rounded-full" />
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <Skeleton className="h-4 w-28 rounded" />
        <Skeleton className="h-3 w-40 rounded" />
      </div>
    </div>
  );
}

function WebsiteLoadingSkeleton() {
  return (
    <div className="flex w-full flex-col gap-2">
      {/* Website Image Skeleton */}
      <Skeleton className="relative aspect-video w-full rounded-lg" />

      {/* Website Name & Favicon Skeleton */}
      <div className="flex items-center gap-2">
        <Skeleton className="h-5 w-5 rounded-full" />
        <Skeleton className="h-4 w-32 rounded" />
      </div>

      {/* Title Skeleton */}
      <Skeleton className="h-4 w-full rounded" />

      {/* Description Skeleton (3 lines) */}
      <div className="flex flex-col gap-1">
        <Skeleton className="h-3 w-full rounded" />
        <Skeleton className="h-3 w-full rounded" />
        <Skeleton className="h-3 w-3/4 rounded" />
      </div>

      {/* URL Link Skeleton */}
      <Skeleton className="h-3 w-48 rounded" />
    </div>
  );
}

function WebsiteErrorState() {
  return (
    <div className="flex items-center gap-2 p-3 text-danger">
      <GlobalIcon className="h-4 w-4" />
      <span className="text-sm">Failed to load preview</span>
    </div>
  );
}

function WebsiteNoPreview() {
  return (
    <div className="flex items-center gap-2 p-3">
      <GlobalIcon className="h-4 w-4 text-ink-muted" />
      <span className="text-sm text-ink-muted">This link has no preview</span>
    </div>
  );
}

interface WebsitePreviewProps {
  href: string;
  metadata: UrlMetadata;
  isStreaming: boolean | undefined;
  failedUrls: Set<string>;
  imageLoading: boolean;
  onImageLoad: () => void;
  onImageError: (url: string) => void;
  target: LinkTarget;
}

function WebsitePreview({
  href,
  metadata,
  isStreaming,
  failedUrls,
  imageLoading,
  onImageLoad,
  onImageError,
  target,
}: Readonly<WebsitePreviewProps>) {
  return (
    <div className="flex w-full flex-col gap-2">
      {/* Website Image */}
      {!isStreaming &&
        metadata.website_image &&
        !failedUrls.has(metadata.website_image) && (
          <div className="relative aspect-video w-full overflow-hidden rounded-lg">
            {imageLoading && (
              <Skeleton className="absolute inset-0 z-10 h-full w-full rounded-lg" />
            )}
            <Image
              src={metadata.website_image}
              alt="Website Image"
              layout="responsive"
              width={280}
              height={157}
              objectFit="cover"
              className="rounded-lg"
              onLoadingComplete={onImageLoad}
              onError={() => onImageError(metadata.website_image!)}
            />
          </div>
        )}

      {/* Website Name & Favicon */}
      {(metadata.website_name ||
        (!isStreaming &&
          metadata.favicon &&
          !failedUrls.has(metadata.favicon))) && (
        <div className="flex items-center gap-2">
          {!isStreaming &&
          metadata.favicon &&
          !failedUrls.has(metadata.favicon) ? (
            <Image
              width={20}
              height={20}
              alt="Fav Icon"
              className="h-5 w-5 rounded-full"
              src={metadata.favicon}
              onError={() => onImageError(metadata.favicon!)}
            />
          ) : (
            <GlobalIcon className="h-5 w-5 text-ink-muted" />
          )}
          {metadata.website_name && (
            <div className="truncate text-sm font-semibold">
              {metadata.website_name}
            </div>
          )}
        </div>
      )}

      {/* Title */}
      {metadata.title && (
        <div className="truncate text-sm font-medium text-ink-strong">
          {metadata.title}
        </div>
      )}

      {/* Description */}
      {metadata.description && (
        <div className="line-clamp-3 text-xs text-ink-muted">
          {metadata.description}
        </div>
      )}

      {/* URL Link */}
      <a
        className="text-xs wrap-anywhere text-accent hover:underline"
        href={href}
        rel="noopener noreferrer"
        target={target}
      >
        {displayHref(href)}
      </a>
    </div>
  );
}

function AnchorPreview({
  href,
  isLoading,
  error,
  metadata,
  isStreaming,
  failedUrls,
  imageLoading,
  onImageLoad,
  onImageError,
  target,
}: Readonly<{
  href: string;
  isLoading: boolean;
  error: unknown;
  metadata: UrlMetadata | null | undefined;
  isStreaming: boolean | undefined;
  failedUrls: Set<string>;
  imageLoading: boolean;
  onImageLoad: () => void;
  onImageError: (url: string) => void;
  target: LinkTarget;
}>) {
  if (isEmailHref(href)) {
    if (isLoading) return <EmailPreviewSkeleton />;
    return (
      <EmailPreview
        email={displayHref(href)}
        name={metadata?.title ?? null}
        avatar={
          metadata?.favicon && !failedUrls.has(metadata.favicon)
            ? metadata.favicon
            : null
        }
        onAvatarError={onImageError}
      />
    );
  }
  if (isLoading) return <WebsiteLoadingSkeleton />;
  if (error) return <WebsiteErrorState />;
  if (metadata) {
    return (
      <WebsitePreview
        href={href}
        metadata={metadata}
        isStreaming={isStreaming}
        failedUrls={failedUrls}
        imageLoading={imageLoading}
        onImageLoad={onImageLoad}
        onImageError={onImageError}
        target={target}
      />
    );
  }
  return <WebsiteNoPreview />;
}

const CustomAnchor = memo(
  ({
    href,
    children,
    isStreaming,
    lightBackground,
    favicon,
  }: {
    href: string | undefined;
    children: ReactNode | string | null;
    isStreaming?: boolean;
    lightBackground?: boolean;
    /** Known icon for the link; set where the metadata endpoint is unreachable (signed-out readers). */
    favicon?: string;
  }) => {
    const elementRef = useRef<HTMLAnchorElement>(null);
    const [isInView, setIsInView] = useState(false);
    const appOrigin = useWindowOrigin();
    const [imageLoading, setImageLoading] = useState(true);

    // Only fetch when element is in view
    const {
      data: metadata,
      isLoading,
      error,
    } = useUrlMetadata(isInView ? href : null);
    const prefetchUrlMetadata = usePrefetchUrlMetadata();

    const [failedUrls, setFailedUrls] = useState<Set<string>>(
      () => new Set(globalFailedUrls),
    );

    // Set up intersection observer to detect when element is in view
    useEffect(() => {
      const element = elementRef.current;
      if (!element || !href) return;

      const observer = new IntersectionObserver(
        ([entry]) => {
          if (entry.isIntersecting) {
            setIsInView(true);
            // Once we've seen it, we don't need to observe anymore
            observer.unobserve(element);
          }
        },
        {
          rootMargin: "100px", // Start fetching 100px before element comes into view
          threshold: 0.1,
        },
      );

      observer.observe(element);

      return () => {
        observer.unobserve(element);
      };
    }, [href]);

    // Handle prefetching on hover for better UX (only if already in view)
    const handleMouseEnter = () => {
      if (href && isInView && !metadata) {
        prefetchUrlMetadata(href);
      }
    };

    const handleImageError = (url: string) => {
      if (!globalFailedUrls.has(url)) {
        globalFailedUrls.add(url);
        setFailedUrls(new Set(globalFailedUrls));
      }
    };

    if (!href) return null;

    const faviconSrc = favicon ?? metadata?.favicon;

    // Links into this app stay in this tab; everything else opens beside it.
    const target = isAppLink(href, appOrigin) ? undefined : "_blank";

    const tooltipContent = (
      <AnchorPreview
        href={href}
        isLoading={isLoading}
        error={error}
        metadata={metadata}
        isStreaming={isStreaming}
        failedUrls={failedUrls}
        imageLoading={imageLoading}
        onImageLoad={() => setImageLoading(false)}
        onImageError={handleImageError}
        target={target}
      />
    );

    const truncatesLabel = isUnbreakableLabel(children);

    return (
      <Tooltip closeDelay={0}>
        <Tooltip.Trigger
          render={(props) => (
            <span
              {...props}
              className={cn(
                props.className,
                "max-w-full",
                truncatesLabel ? "align-bottom" : "align-baseline",
              )}
            />
          )}
        >
          <a
            ref={elementRef}
            href={href}
            className={cn(
              "max-w-full cursor-pointer rounded-sm px-1 text-sm font-medium transition-all",
              truncatesLabel
                ? "inline-block truncate align-bottom"
                : "inline-flex items-center gap-1 align-baseline wrap-anywhere",
              lightBackground ? LIGHT_BUBBLE_LINK : DARK_BUBBLE_LINK,
            )}
            rel="noopener noreferrer"
            target={target}
            onMouseEnter={handleMouseEnter}
          >
            {!isStreaming && faviconSrc && !failedUrls.has(faviconSrc) && (
              <Image
                width={14}
                height={14}
                alt="Favicon"
                className={cn(
                  "h-3.5 w-3.5 shrink-0",
                  isEmailHref(href) ? "rounded-full" : "rounded-sm",
                  truncatesLabel && "mr-1 inline-block align-[-2px]",
                )}
                src={faviconSrc}
                onError={() => handleImageError(faviconSrc)}
              />
            )}
            {children}
          </a>
        </Tooltip.Trigger>
        <Tooltip.Content
          showArrow
          className={overlayVariants({
            className: toneVariants({
              tone: "strong",
              className: hairlineVariants({
                className: "relative max-w-[280px] min-w-[280px] border-2 p-3",
              }),
            }),
          })}
        >
          {tooltipContent}
        </Tooltip.Content>
      </Tooltip>
    );
  },
  (prevProps, nextProps) => {
    // Only re-render if href, children, isStreaming, lightBackground, or favicon change
    return (
      prevProps.href === nextProps.href &&
      prevProps.children === nextProps.children &&
      prevProps.isStreaming === nextProps.isStreaming &&
      prevProps.lightBackground === nextProps.lightBackground &&
      prevProps.favicon === nextProps.favicon
    );
  },
);

CustomAnchor.displayName = "CustomAnchor";

export default CustomAnchor;

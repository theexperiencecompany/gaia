const FAVICON_SERVICE = "https://www.google.com/s2/favicons";
const LINK_FAVICON_SIZE_PX = 64;

/** The Google favicon service's icon for a host, at the given pixel size. */
export function faviconUrl(host: string, size: number): string {
  return `${FAVICON_SERVICE}?domain=${encodeURIComponent(host)}&sz=${size}`;
}

/** Favicon image URL for an http(s) link, or null for anything else (mailto:, relative, malformed). */
export function getFaviconUrl(href: string): string | null {
  try {
    const { protocol, hostname } = new URL(href);
    if (protocol !== "http:" && protocol !== "https:") return null;
    return faviconUrl(hostname, LINK_FAVICON_SIZE_PX);
  } catch {
    return null;
  }
}

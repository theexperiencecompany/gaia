const FAVICON_SERVICE = "https://www.google.com/s2/favicons";
const FAVICON_SIZE_PX = 64;

/** Favicon image URL for an http(s) link, or null for anything else (mailto:, relative, malformed). */
export function getFaviconUrl(href: string): string | null {
  try {
    const { protocol, hostname } = new URL(href);
    if (protocol !== "http:" && protocol !== "https:") return null;
    return `${FAVICON_SERVICE}?domain=${hostname}&sz=${FAVICON_SIZE_PX}`;
  } catch {
    return null;
  }
}

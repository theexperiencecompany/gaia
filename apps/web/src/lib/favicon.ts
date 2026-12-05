const FAVICON_SERVICE = "https://www.google.com/s2/favicons";

/** The Google favicon service's icon for a host, at the given pixel size. */
export function faviconUrl(host: string, size: number): string {
  return `${FAVICON_SERVICE}?domain=${encodeURIComponent(host)}&sz=${size}`;
}

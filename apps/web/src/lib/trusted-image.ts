import { apiBaseUrl } from "@/lib/api/baseUrl";

/** The API routes that serve a user's own files and screenshots, below the API's base path. */
const API_IMAGE_PATH =
  /^\/(?:blobs\/[^/]+\/[^/]+|browser\/shots\/[^/]+\/[^/]+|sessions\/[^/]+\/(?:artifacts|uploads)\/.+)$/;

/** Folders of this site that hold only files we ship; its other paths can proxy or redirect. */
const SITE_IMAGE_PATH = /^\/(?:images|brand|badges)\//;

/** True when GAIA serves the image itself, so loading it tells no one else anything. */
export function isTrustedImage(url: URL, siteOrigin: string): boolean {
  if (url.protocol === "data:" || url.protocol === "blob:") return true;
  if (url.origin === siteOrigin && SITE_IMAGE_PATH.test(url.pathname))
    return true;
  const api = new URL(apiBaseUrl, siteOrigin);
  const base = api.pathname.replace(/\/$/, "");
  return (
    url.origin === api.origin &&
    url.pathname.startsWith(`${base}/`) &&
    API_IMAGE_PATH.test(url.pathname.slice(base.length))
  );
}

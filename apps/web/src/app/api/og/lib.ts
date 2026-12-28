import { siteConfig } from "@/lib/seo";
import { getServerApiBaseUrl } from "@/lib/serverApiBaseUrl";

export const OG_WIDTH = 1200;
export const OG_HEIGHT = 630;

export async function loadGoogleFont(
  font: string,
  text: string,
): Promise<ArrayBuffer> {
  const url = `https://fonts.googleapis.com/css2?family=${font}&text=${encodeURIComponent(text)}`;
  const cssResponse = await fetch(url);
  if (!cssResponse.ok) {
    throw new Error(`failed to load font stylesheet (${cssResponse.status})`);
  }
  const css = await cssResponse.text();
  const resource = /src: url\((.+)\) format\('(opentype|truetype)'\)/.exec(css);

  if (resource) {
    const fontResponse = await fetch(resource[1]);
    if (fontResponse.status === 200) {
      return await fontResponse.arrayBuffer();
    }
  }

  throw new Error("failed to load font data");
}

/** Where a card's pictures and font are read from: in development, the running checkout's own. */
export function getBaseUrl(requestUrl: string): string {
  return process.env.NODE_ENV === "development"
    ? new URL(requestUrl).origin
    : siteConfig.url;
}

export function getApiBaseUrl(): string {
  return getServerApiBaseUrl() ?? "";
}

/** A visitor's value as one segment of an API path, or null when it can only name a parent. */
export function pathSegment(value: string): string | null {
  // URL parsing resolves these even when percent-encoded, so encoding cannot make them safe.
  if (value === "." || value === "..") return null;
  return encodeURIComponent(value);
}

export function truncateText(text: string, maxLength: number): string {
  return text.length > maxLength ? `${text.slice(0, maxLength)}...` : text;
}

export function createErrorResponse(): Response {
  return new Response("Failed to generate the image", { status: 500 });
}

/**
 * Fetch any external image and convert to base64 data URI
 * This allows Satori to render images it normally can't handle (external SVG, etc)
 * Works without requiring heavy dependencies like Sharp
 *
 * Note: ICO files are NOT supported - Satori cannot render them even as base64.
 * Changing MIME type doesn't convert the binary format.
 */
export async function fetchImageAsBase64(url: string): Promise<string | null> {
  try {
    // Skip ICO files upfront - Satori cannot render them
    const lowercaseUrl = url.toLowerCase();
    if (lowercaseUrl.includes(".ico")) {
      return null;
    }

    const response = await fetch(url, {
      headers: {
        Accept: "image/*",
        "User-Agent": "Mozilla/5.0 (compatible; GAIA-OG/1.0)",
      },
    });

    if (!response.ok) {
      return null;
    }

    const contentType = response.headers.get("content-type") || "image/png";
    const mimeType = contentType.split(";")[0].trim();

    if (
      mimeType === "image/x-icon" ||
      mimeType === "image/vnd.microsoft.icon"
    ) {
      return null;
    }

    const arrayBuffer = await response.arrayBuffer();
    const base64 = Buffer.from(arrayBuffer).toString("base64");

    return `data:${mimeType};base64,${base64}`;
  } catch (error) {
    console.error(`[OG Image] Error fetching image as base64:`, error);
    return null;
  }
}

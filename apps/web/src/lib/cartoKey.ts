const CARTO_HOST = /(^|\.)basemaps\.cartocdn\.com$/;

/**
 * CARTO stamps "API KEY REQUIRED" on a map tile fetched without a key. It travels in the
 * tile URL, so it is public, and CARTO accepts it only from the domains it was issued for.
 */
export function withCartoKey(url: string): { url: string } {
  const key = process.env.NEXT_PUBLIC_CARTO_BASEMAPS_KEY;
  // Matched as text: a tile template's {z}/{x}/{y} must reach MapLibre unescaped.
  if (!key || !CARTO_HOST.test(url.split("/")[2] ?? "")) return { url };
  // A style fetched with a key names its own tiles, sprites and fonts with it already.
  if (/[?&]key=/.test(url)) return { url };
  const separator = url.includes("?") ? "&" : "?";
  return { url: `${url}${separator}key=${encodeURIComponent(key)}` };
}

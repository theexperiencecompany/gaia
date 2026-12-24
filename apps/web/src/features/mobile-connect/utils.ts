import { trimTrailingSlashes } from "@shared/utils";

const trimOrigin = (origin: string): string =>
  trimTrailingSlashes(origin.trim()).replace(/\/api\/v1$/, "");

/** The API origins the phone may claim a code from, first choice first. */
function claimOrigins(): string {
  const primary = trimOrigin(
    process.env.NEXT_PUBLIC_MOBILE_API_ORIGIN ??
      process.env.NEXT_PUBLIC_API_BASE_URL ??
      "",
  );
  const fallback = trimOrigin(
    process.env.NEXT_PUBLIC_MOBILE_API_FALLBACK_ORIGIN ?? "",
  );
  return fallback && fallback !== primary ? `${primary},${fallback}` : primary;
}

/** What the pairing QR holds: a page the Camera app can open, and the in-app scanner can read. */
export function pairingUrl(code: string): string {
  const base = trimOrigin(
    process.env.NEXT_PUBLIC_MOBILE_CONNECT_BASE_URL || window.location.origin,
  );
  return `${base}/connect-phone?code=${encodeURIComponent(code)}&api=${encodeURIComponent(claimOrigins())}`;
}

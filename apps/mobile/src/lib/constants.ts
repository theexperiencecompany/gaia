export const APP_NAME = "GAIA";

/** The screens under /dev: in development, and in the builds made to measure the app. */
export const DEV_SCREENS =
  __DEV__ || process.env.EXPO_PUBLIC_DEV_SCREENS === "1";

/** Origin the app talks to by default (Google login uses this cloud account path). */
export const CLOUD_API_ORIGIN = (
  process.env.EXPO_PUBLIC_API_URL ?? "https://api.heygaia.io"
)
  .trim()
  .replace(/\/+$/, "")
  .replace(/\/api\/v1$/, "");

const WEB_ORIGIN = (
  process.env.EXPO_PUBLIC_WEB_URL ?? "https://heygaia.io"
).replace(/\/+$/, "");

/** The address of a web app path, such as "/marketplace". */
export function webUrl(path: string): string {
  return `${WEB_ORIGIN}${path}`;
}

export const AUTH_REDIRECT_URI = "gaiamobile://auth/callback";
/** Where the server ends the sign-in of an app connected from this phone. */
export const CONNECT_RETURN_URI = "gaiamobile://integrations/connected";
export const QR_AUTH_URL = "gaiamobile://auth/qr";

export const CLIENT_TYPE_HEADERS: Readonly<Record<string, string>> = {
  "X-Client-Type": "mobile",
};

export function normalizeOrigin(origin: string): string {
  return origin
    .trim()
    .replace(/\/+$/, "")
    .replace(/\/api\/v1$/, "");
}

export function apiUrl(path: string, origin: string): string {
  const cleanPath = path.startsWith("/") ? path : `/${path}`;
  return `${normalizeOrigin(origin)}/api/v1${cleanPath}`;
}

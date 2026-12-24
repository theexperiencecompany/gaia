import * as ExpoLinking from "expo-linking";
import { CLOUD_API_ORIGIN, normalizeOrigin } from "@/lib/constants";

/** Reads `code` and `api` from a connect-phone URL or `gaiamobile://auth/qr` link. */
export function parseQrPayload(
  data: string,
): { code: string; api?: string } | null {
  const parsed = ExpoLinking.parse(data.trim());
  const rawCode = parsed.queryParams?.code;
  const rawApi = parsed.queryParams?.api;
  const code = typeof rawCode === "string" ? rawCode.trim() : "";
  if (!code) return null;
  const api =
    typeof rawApi === "string" && rawApi.trim() ? rawApi.trim() : undefined;
  return { code, api };
}

/** The origins a sign-in code names ("primary,fallback"), in the order to try them. */
export function parseOrigins(api: string): string[] {
  const origins = [
    ...new Set(api.split(",").map(normalizeOrigin).filter(Boolean)),
  ];
  return origins.length > 0 ? origins : [CLOUD_API_ORIGIN];
}

/** The server a code signs in to when it isn't GAIA's own, as the person would read it. */
export function otherServerOf(api: string): string | null {
  const others = parseOrigins(api).filter(
    (origin) => origin !== CLOUD_API_ORIGIN,
  );
  return others.length > 0 ? others.join(" or ") : null;
}

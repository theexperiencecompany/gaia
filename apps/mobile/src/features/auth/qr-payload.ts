import * as ExpoLinking from "expo-linking";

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

import { trimTrailingSlashes } from "@shared/utils";
import type { Metadata } from "next";
import { MOBILE_INSTALL_URL } from "@/features/mobile-connect/constants";
import { ConnectPhoneLanding } from "./ConnectPhoneLanding";

export const metadata: Metadata = {
  title: "Finish signing in to GAIA",
  description: "Finish signing in to the GAIA app on your phone.",
  robots: { index: false, follow: false },
};

function firstParam(value: string | string[] | undefined): string | null {
  if (Array.isArray(value)) return value[0] ?? null;
  return value ?? null;
}

export default async function ConnectPhonePage({
  searchParams,
}: Readonly<{
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}>) {
  const params = await searchParams;
  const code = firstParam(params.code)?.trim() || null;
  const apiFromQuery = firstParam(params.api)?.trim() || null;
  const apiOrigin = trimTrailingSlashes(
    apiFromQuery ||
      (process.env.NEXT_PUBLIC_MOBILE_API_ORIGIN ??
        process.env.NEXT_PUBLIC_API_BASE_URL ??
        "https://api.heygaia.io"),
  ).replace(/\/api\/v1$/, "");

  return (
    <ConnectPhoneLanding
      code={code}
      apiOrigin={apiOrigin}
      installUrl={MOBILE_INSTALL_URL}
    />
  );
}

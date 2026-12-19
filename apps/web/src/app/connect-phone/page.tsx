import type { Metadata } from "next";
import { ConnectPhoneLanding } from "./ConnectPhoneLanding";

export const metadata: Metadata = {
  title: "Open Gaia on your phone",
  description: "Finish signing in to the Gaia app on your phone.",
  robots: { index: false, follow: false },
};

function firstParam(value: string | string[] | undefined): string | null {
  if (Array.isArray(value)) return value[0] ?? null;
  return value ?? null;
}

export default async function ConnectPhonePage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = await searchParams;
  const code = firstParam(params.code)?.trim() || null;
  const apiFromQuery = firstParam(params.api)?.trim() || null;
  const apiOrigin = (
    apiFromQuery ||
    (process.env.NEXT_PUBLIC_MOBILE_API_ORIGIN ??
      process.env.NEXT_PUBLIC_API_BASE_URL ??
      "https://api.heygaia.io")
  )
    .replace(/\/+$/, "")
    .replace(/\/api\/v1$/, "");
  const installUrl = process.env.NEXT_PUBLIC_MOBILE_INSTALL_URL?.trim() || null;

  return (
    <ConnectPhoneLanding
      code={code}
      apiOrigin={apiOrigin}
      installUrl={installUrl}
    />
  );
}

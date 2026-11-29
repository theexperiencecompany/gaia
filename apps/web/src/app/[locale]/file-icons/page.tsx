import { EffectFileIconsBranch } from "@/components/effect/EffectUtilityBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import FileIconsPrototypeClient from "./client";

interface FileIconsPageProps {
  searchParams: Promise<{ effect?: string }>;
}

/**
 * The dev prototype is a client page with local state, so the `?effect=1`
 * branch lives in a server page that chooses between it and the unchanged
 * React prototype in `client.tsx`.
 */
export default async function FileIconsPrototypePage({
  searchParams,
}: Readonly<FileIconsPageProps>) {
  const { effect } = await searchParams;

  return effect === "1" && EFFECT_UI_ENABLED ? (
    <EffectFileIconsBranch
      apiBaseUrl={process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/"}
    />
  ) : (
    <FileIconsPrototypeClient />
  );
}

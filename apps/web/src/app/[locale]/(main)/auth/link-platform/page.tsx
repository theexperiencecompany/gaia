import type { LinkPlatformProps } from "@heygaia/effect-ui/pages/app/LinkPlatformPage";
import LinkPlatformClient from "@/app/[locale]/(main)/auth/link-platform/client";
import { EffectLinkPlatformBranch } from "@/components/effect/EffectUtilityBranch";
import {
  BOT_PLATFORM_ICONS,
  BOT_PLATFORM_LABELS,
  isBotPlatform,
} from "@/config/botPlatforms";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";

interface LinkPlatformPageProps {
  searchParams: Promise<{
    platform?: string | string[];
    token?: string | string[];
    effect?: string;
  }>;
}

/**
 * searchParams surfaces duplicate query keys as `string[]`; the client expects a
 * single string. Collapse to the first value (or null) so the platform lookup
 * and API call always receive the right shape.
 */
function firstValue(value: string | string[] | undefined): string | null {
  if (Array.isArray(value)) return value[0] ?? null;
  return value ?? null;
}

export default async function LinkPlatformPage({
  searchParams,
}: Readonly<LinkPlatformPageProps>) {
  const { platform, token, effect } = await searchParams;
  const platformValue = firstValue(platform);
  const tokenValue = firstValue(token);

  if (effect === "1" && EFFECT_UI_ENABLED) {
    const known =
      platformValue !== null && isBotPlatform(platformValue)
        ? platformValue
        : null;
    const content: LinkPlatformProps = {
      platformName: known === null ? null : BOT_PLATFORM_LABELS[known],
      iconSrc: known === null ? null : BOT_PLATFORM_ICONS[known],
      hasToken: tokenValue !== null && tokenValue !== "",
    };

    return (
      <EffectLinkPlatformBranch
        apiBaseUrl={process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/"}
        content={content}
      />
    );
  }

  return <LinkPlatformClient platform={platformValue} token={tokenValue} />;
}

import type { Metadata } from "next";
import { EffectMarketingBotsBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { BOT_PLATFORM_ICONS, BOT_PLATFORM_LABELS } from "@/config/botPlatforms";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import BotsPage from "@/features/bots/components/BotsPage";
import {
  BOTS,
  type BotConfig,
  SELFHOST_BOT_COPY,
  SELFHOST_BOT_PLATFORMS,
  SELFHOST_BOTS_DOCS_URL,
} from "@/features/bots/constants";
import {
  BOT_COMMAND_GROUPS,
  BOT_PLATFORM_REACH,
  BOTS_FAQS,
} from "@/features/bots/pageContent";
import { isSelfhostWeb } from "@/lib/selfhost";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generatePageMetadata,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "GAIA Bots for Telegram, Discord, Slack, and WhatsApp",
  description:
    "Chat with GAIA on Discord, Telegram, Slack, WhatsApp, and iMessage. Delegate tasks, get answers, and run workflows, without leaving the apps you already use.",
  path: "/bots",
  keywords: [
    "GAIA bots",
    "Discord bot",
    "Telegram bot",
    "Slack bot",
    "WhatsApp bot",
    "iMessage bot",
    "AI assistant bot",
    "GAIA Discord",
    "GAIA Telegram",
    "chat with AI",
    "messaging bot",
  ],
});

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

/**
 * The cards `useBotCards()` produces, resolved at the route so both branches
 * read one list. A self-hosted instance's own bot links come from
 * `GET /setup/status`; the preview shows the command that adds each bot
 * instead, which the route report lists as its one gap.
 */
function botCardsFor(hosted: boolean) {
  if (hosted) {
    return BOTS.map((bot) => ({ ...bot, reach: BOT_PLATFORM_REACH[bot.id] }));
  }

  return SELFHOST_BOT_PLATFORMS.map(
    (platform): BotConfig & { reach: string } => ({
      id: platform,
      icon: BOT_PLATFORM_ICONS[platform],
      name: BOT_PLATFORM_LABELS[platform],
      description: SELFHOST_BOT_COPY[platform].description,
      reach: BOT_PLATFORM_REACH[platform],
      secondaryAction: {
        label: "Read the Docs",
        href: SELFHOST_BOTS_DOCS_URL,
        external: true,
      },
      setupCommand: `gaia bots add ${platform}`,
    }),
  );
}

interface BotsPageProps {
  searchParams: Promise<{ effect?: string }>;
}

export default async function Bots({ searchParams }: Readonly<BotsPageProps>) {
  const { effect } = await searchParams;
  const webPageSchema = generateWebPageSchema(
    "GAIA Bot Integrations",
    "Chat with GAIA on Discord, Telegram, Slack, WhatsApp, and iMessage.",
    `${siteConfig.url}/bots`,
    [
      { name: "Home", url: siteConfig.url },
      { name: "Bots", url: `${siteConfig.url}/bots` },
    ],
  );
  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Bots", url: `${siteConfig.url}/bots` },
  ]);
  const hosted = !isSelfhostWeb();

  return (
    <>
      <JsonLd
        data={[
          webPageSchema,
          breadcrumbSchema,
          generateFAQSchema(BOTS_FAQS),
          generateProductSchema(),
        ]}
      />
      {effect === "1" && EFFECT_UI_ENABLED ? (
        <EffectMarketingBotsBranch
          apiBaseUrl={API_BASE_URL}
          bots={botCardsFor(hosted)}
          commandGroups={BOT_COMMAND_GROUPS}
          faqs={BOTS_FAQS}
          hosted={hosted}
        />
      ) : (
        <BotsPage />
      )}
    </>
  );
}

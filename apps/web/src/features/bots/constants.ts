import { BOT_URLS, TELEGRAM_BOT_USERNAME } from "@shared/constants/bots";
import { BOT_PLATFORM_ICONS, type BotPlatform } from "@/config/botPlatforms";
import { SIGNUP_PATH } from "@/features/auth/constants";
import { LINKED_ACCOUNTS_SETTINGS_PATH } from "@/features/settings/constants";

export type { BotPlatform };

/** GAIA Cloud's bots; a self-hosted instance reaches its own through useBotLinks. */
export const BOT_LINKS: Record<BotPlatform, string> = {
  discord: BOT_URLS.discordInstall,
  telegram: BOT_URLS.telegram,
  slack: BOT_URLS.slackInstall,
  whatsapp: BOT_URLS.whatsapp,
  imessage: LINKED_ACCOUNTS_SETTINGS_PATH,
};

/** iMessage is connected from a signed-in page, so a signed-out visitor signs up first; onboarding offers the connect step. */
export const SIGNED_OUT_BOT_LINKS: Record<BotPlatform, string> = {
  ...BOT_LINKS,
  imessage: SIGNUP_PATH,
};

export interface BotAction {
  label: string;
  href: string;
  external?: boolean;
}

export interface BotConfig {
  id: BotPlatform;
  icon: string;
  name: string;
  description: string;
  primaryAction?: BotAction;
  secondaryAction?: BotAction;
  /** The command that sets this bot up on a self-hosted instance that runs none yet. */
  setupCommand?: string;
}

export const BOTS: BotConfig[] = [
  {
    id: "discord",
    icon: BOT_PLATFORM_ICONS.discord,
    name: "Discord",
    description: "@mention it in any channel, or DM it voice notes and files.",
    primaryAction: {
      label: "Add to Server",
      href: BOT_LINKS.discord,
      external: true,
    },
    secondaryAction: {
      label: "Join Discord server",
      href: BOT_URLS.discord,
      external: true,
    },
  },
  {
    id: "telegram",
    icon: BOT_PLATFORM_ICONS.telegram,
    name: "Telegram",
    description: `Message @${TELEGRAM_BOT_USERNAME}, or @mention it in your group chats.`,
    primaryAction: {
      label: "Open in Telegram",
      href: BOT_LINKS.telegram,
      external: true,
    },
    secondaryAction: {
      label: "Telegram docs",
      href: "https://docs.heygaia.io/bots/telegram",
      external: true,
    },
  },
  {
    id: "slack",
    icon: BOT_PLATFORM_ICONS.slack,
    name: "Slack",
    description: "@mention it in a channel, type /gaia, or send it a DM.",
    primaryAction: {
      label: "Add to Workspace",
      href: BOT_LINKS.slack,
    },
  },
  {
    id: "whatsapp",
    icon: BOT_PLATFORM_ICONS.whatsapp,
    name: "WhatsApp",
    description:
      "Send it a voice note, a photo or a document, like any contact.",
    primaryAction: {
      label: "Open in WhatsApp",
      href: BOT_LINKS.whatsapp,
      external: true,
    },
    secondaryAction: {
      label: "WhatsApp community",
      href: "https://whatsapp.heygaia.io",
      external: true,
    },
  },
  {
    id: "imessage",
    icon: BOT_PLATFORM_ICONS.imessage,
    name: "iMessage",
    description: "Another conversation in blue bubbles, right in Messages.",
    primaryAction: {
      label: "Connect Your Number",
      href: BOT_LINKS.imessage,
    },
    secondaryAction: {
      label: "iMessage docs",
      href: "https://docs.heygaia.io/guides/imessage-bot",
      external: true,
    },
  },
];

/** The bots a self-hosted instance can run, each added with `gaia bots add`. */
export const SELFHOST_BOT_PLATFORMS = [
  "telegram",
  "discord",
  "slack",
] as const satisfies readonly BotPlatform[];

/** What each self-hosted bot's card says and does; GAIA Cloud's copy names its own bots. */
export const SELFHOST_BOT_COPY: Record<
  (typeof SELFHOST_BOT_PLATFORMS)[number],
  { description: string; actionLabel: string }
> = {
  telegram: {
    description: "Message your own instance's bot, one-on-one.",
    actionLabel: "Start Chatting",
  },
  discord: {
    description: "@mention your instance's bot in a server, or DM it.",
    actionLabel: "Add to Server",
  },
  slack: {
    description: "@mention your instance's bot in a channel, or DM it.",
    actionLabel: "Open Slack",
  },
};

export const SELFHOST_BOTS_DOCS_URL =
  "https://docs.heygaia.io/self-hosting/bots";

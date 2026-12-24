/** The name and icon of each place GAIA can reach a user. Icon paths are served by the web app. */

import type { NotificationChannel } from "../api/generated";
import type { BotPlatform } from "./platforms";

export const BOT_PLATFORM_LABELS: Record<BotPlatform, string> = {
  telegram: "Telegram",
  whatsapp: "WhatsApp",
  imessage: "iMessage",
  slack: "Slack",
  discord: "Discord",
};

export const BOT_PLATFORM_ICONS: Record<BotPlatform, string> = {
  telegram: "/images/icons/macos/telegram.webp",
  whatsapp: "/images/icons/macos/whatsapp.webp",
  imessage: "/images/icons/macos/imessage.webp",
  slack: "/images/icons/macos/slack.webp",
  discord: "/images/icons/macos/discord.webp",
};

// Channel-level maps extend the platform maps with the channels that are not bot
// platforms: the always-available in-app channel (delivered over WebSocket),
// email (delivered to the account address) and the GAIA app on the user's phone.
export const NOTIFICATION_CHANNEL_LABELS: Record<NotificationChannel, string> =
  {
    ...BOT_PLATFORM_LABELS,
    inapp: "In-app",
    email: "Email",
    mobile: "Phone",
  };

export const NOTIFICATION_CHANNEL_ICONS: Record<NotificationChannel, string> = {
  ...BOT_PLATFORM_ICONS,
  inapp: "/images/icons/macos/gaia.webp",
  email: "/images/icons/macos/mail.webp",
  mobile: "/images/icons/macos/gaia.webp",
};

export function isNotificationChannel(
  value: string,
): value is NotificationChannel {
  return Object.hasOwn(NOTIFICATION_CHANNEL_LABELS, value);
}

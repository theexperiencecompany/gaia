import type { NotificationChannel } from "@gaia/shared/api/generated";
import { NOTIFICATION_CHANNEL_ICONS } from "@gaia/shared/constants/channels";
import type { ImageRequireSource } from "react-native";

/** The web app's own icon files, built into the app so they show with no connection. */
const CHANNEL_IMAGES: Record<NotificationChannel, ImageRequireSource> = {
  telegram: require("../../../web/public/images/icons/macos/telegram.webp"),
  whatsapp: require("../../../web/public/images/icons/macos/whatsapp.webp"),
  imessage: require("../../../web/public/images/icons/macos/imessage.webp"),
  slack: require("../../../web/public/images/icons/macos/slack.webp"),
  discord: require("../../../web/public/images/icons/macos/discord.webp"),
  inapp: require("../../../web/public/images/icons/macos/gaia.webp"),
  email: require("../../../web/public/images/icons/macos/mail.webp"),
  mobile: require("../../../web/public/images/icons/macos/gaia.webp"),
};

/** The built-in image for each icon path the web app serves. */
export const BUILT_IN_IMAGES = new Map(
  (Object.keys(CHANNEL_IMAGES) as NotificationChannel[]).map((channel) => [
    NOTIFICATION_CHANNEL_ICONS[channel],
    CHANNEL_IMAGES[channel],
  ]),
);

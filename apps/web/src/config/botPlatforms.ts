import {
  BOT_PLATFORM_IDS,
  type BotPlatform,
} from "@shared/constants/platforms";

export {
  BOT_PLATFORM_ICONS,
  BOT_PLATFORM_LABELS,
} from "@shared/constants/channels";

export { BOT_AUTH_COMMAND } from "@shared/settings/platformLinks";

export type { BotPlatform };

export const BOT_PLATFORMS = BOT_PLATFORM_IDS;

export function isBotPlatform(value: string): value is BotPlatform {
  return (BOT_PLATFORMS as readonly string[]).includes(value);
}

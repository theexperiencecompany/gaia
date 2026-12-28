import type {
  GetPlatformLinksResponse,
  InitiatePlatformConnectResponse,
} from "../api/generated";
import { BOT_PLATFORM_LABELS } from "../constants/channels";
import type { BotPlatform } from "../constants/platforms";
import type { PlatformLinksApi, SettingsCache } from "./ports";
import { settingsKeys } from "./queries";

interface LinkedPlatformDetails {
  description: string;
  connectedDescription: string;
  premium?: boolean;
  requiresPhone?: boolean;
  /** The linked account has a DM chat the web app can open. */
  chat?: boolean;
}

export const LINKED_PLATFORM_DETAILS: Record<
  BotPlatform,
  LinkedPlatformDetails
> = {
  telegram: {
    description: "Chat with GAIA on Telegram",
    connectedDescription: "Message your bot on Telegram to chat with GAIA",
    chat: true,
  },
  whatsapp: {
    description: "Connect GAIA to WhatsApp (Beta)",
    connectedDescription: "Message GAIA on WhatsApp",
    chat: true,
  },
  imessage: {
    description: "Text GAIA over iMessage (Pro)",
    connectedDescription: "Message GAIA from your iPhone or Mac",
    premium: true,
    requiresPhone: true,
    chat: true,
  },
  slack: {
    description: "Bring GAIA into your Slack workspace",
    connectedDescription: "Use /gaia in Slack to chat with GAIA",
  },
  discord: {
    description: "Use GAIA directly from Discord servers and DMs",
    connectedDescription: "Use /gaia in Discord to chat with GAIA",
  },
};

/** The message that finishes a link made by texting GAIA. */
export const BOT_AUTH_COMMAND = "/auth";

/**
 * Opens Messages with the text typed in. iOS reads `sms:<number>&body=<text>`;
 * it ignores the RFC's `?body=`, and iMessage is Apple only.
 */
export function imessageHandoffLink(contactNumber: string, text: string) {
  return `sms:${contactNumber}&body=${encodeURIComponent(text)}`;
}

/** The same handoff for a QR code: cameras read `SMSTO:`, not iOS's own `sms:` form. */
export function imessageHandoffQr(contactNumber: string, text: string) {
  return `SMSTO:${contactNumber}:${text}`;
}

export const E164_PHONE_PATTERN = /^\+[1-9]\d{6,14}$/;

/** "Connected as Name (@handle)", or plain "Connected" when the link names no one. */
export function connectedAsLabel(user: string | undefined): string {
  return user ? `Connected as ${user}` : "Connected";
}

export function readPlatformLink(
  links: GetPlatformLinksResponse["platform_links"] | null | undefined,
  platform: BotPlatform,
) {
  const link = links?.[platform];
  const handle = link?.username ? `@${link.username}` : undefined;
  return {
    isLinked: link?.platformUserId != null,
    /** "Name (@handle)", "@handle", or undefined when the link carries neither. */
    linkedAs:
      [link?.displayName, link?.displayName && handle ? `(${handle})` : handle]
        .filter(Boolean)
        .join(" ") || undefined,
  };
}

/** What the user has to do next to finish the link the server started. */
export function connectStep(response: InitiatePlatformConnectResponse) {
  const actionLink = response.action_link ?? undefined;
  if (response.auth_url)
    return { kind: "oauth" as const, url: response.auth_url };
  if (response.contact_number)
    return {
      kind: "text" as const,
      contactNumber: response.contact_number,
      actionLink,
    };
  if (response.auth_type === "manual" && response.instructions)
    return {
      kind: "instructions" as const,
      instructions: response.instructions,
      actionLink,
    };
  return { kind: "none" as const };
}

interface DisconnectPorts {
  api: Pick<PlatformLinksApi, "disconnect">;
  cache: SettingsCache;
  onSuccess: (message: string) => void;
  onError: (message: string, error: unknown) => void;
}

export function disconnectPlatformMutation({
  api,
  cache,
  onSuccess,
  onError,
}: DisconnectPorts) {
  return {
    mutationFn: api.disconnect,
    onSuccess: (_response: unknown, platform: BotPlatform) => {
      onSuccess(`Disconnected from ${BOT_PLATFORM_LABELS[platform]}`);
      return cache.invalidateQueries({ queryKey: settingsKeys.platformLinks });
    },
    onError: (error: unknown, platform: BotPlatform) =>
      onError(`Couldn't disconnect ${BOT_PLATFORM_LABELS[platform]}`, error),
  };
}

import type {
  ChannelPreferences,
  QuietHours,
} from "@gaia/shared/api/generated";
import { apiRequest } from "@/lib/api";

export const NOTIFICATION_CHANNELS = [
  "email",
  "telegram",
  "whatsapp",
  "imessage",
  "slack",
  "discord",
] as const satisfies readonly (keyof ChannelPreferences)[];

export type ChannelWithSwitch = keyof ChannelPreferences;

export const CHANNEL_LABELS: Record<ChannelWithSwitch, string> = {
  email: "Email",
  telegram: "Telegram",
  whatsapp: "WhatsApp",
  imessage: "iMessage",
  slack: "Slack",
  discord: "Discord",
};

export const PLATFORM_KEYS = [
  "telegram",
  "whatsapp",
  "imessage",
  "slack",
  "discord",
] as const;

export const PLATFORM_LABELS: Record<string, string> = {
  telegram: "Telegram",
  whatsapp: "WhatsApp",
  imessage: "iMessage",
  slack: "Slack",
  discord: "Discord",
};

export type PlatformLinks = Record<string, Record<string, unknown>>;

export function fetchQuietHours(): Promise<QuietHours> {
  return apiRequest<QuietHours>("/user/quiet-hours");
}

export async function updateQuietHours(hours: QuietHours): Promise<QuietHours> {
  return apiRequest<QuietHours>("/user/quiet-hours", {
    method: "PATCH",
    body: hours,
  });
}

export function fetchChannelPreferences(): Promise<ChannelPreferences> {
  return apiRequest<ChannelPreferences>("/notifications/preferences/channels");
}

export async function updateChannelPreference(
  channel: ChannelWithSwitch,
  enabled: boolean,
): Promise<void> {
  await apiRequest("/notifications/preferences/channels", {
    method: "PUT",
    body: { [channel]: enabled },
  });
}

export async function fetchPlatformLinks(): Promise<PlatformLinks> {
  const response = await apiRequest<{ platform_links?: PlatformLinks }>(
    "/platform-links",
  );
  return response.platform_links ?? {};
}

export async function disconnectPlatform(platform: string): Promise<void> {
  await apiRequest(`/platform-links/${encodeURIComponent(platform)}`, {
    method: "DELETE",
  });
}

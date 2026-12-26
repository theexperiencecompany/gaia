import type { PlatformLinksApi, PreferencesApi } from "./ports";

export const settingsKeys = {
  platformLinks: ["user", "platform-links"] as const,
  channels: ["user", "notification-channels"] as const,
  quietHours: ["user", "quiet-hours"] as const,
  chatChannelPriority: ["user", "chat-channel-priority"] as const,
  accountDeletion: ["user", "deletion"] as const,
  briefingSchedule: ["briefings", "schedule"] as const,
};

export const channelPreferencesOptions = (
  api: Pick<PreferencesApi, "fetchChannels">,
) => ({ queryKey: settingsKeys.channels, queryFn: api.fetchChannels });

export const quietHoursOptions = (
  api: Pick<PreferencesApi, "fetchQuietHours">,
) => ({ queryKey: settingsKeys.quietHours, queryFn: api.fetchQuietHours });

export const chatChannelPriorityOptions = (
  api: Pick<PreferencesApi, "fetchChatChannelPriority">,
) => ({
  queryKey: settingsKeys.chatChannelPriority,
  queryFn: api.fetchChatChannelPriority,
});

export const platformLinksOptions = (api: Pick<PlatformLinksApi, "fetch">) => ({
  queryKey: settingsKeys.platformLinks,
  queryFn: api.fetch,
});

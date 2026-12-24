import type {
  ChannelPreferences,
  ChatChannelOrder,
  DisconnectPlatformResponse,
  GetPlatformLinksResponse,
  InitiatePlatformConnectResponse,
  QuietHours,
} from "../api/generated";
import type { BotPlatform } from "../constants/platforms";
import type { ChannelPlatform } from "../types/notification";

/** The app's calls for where and when GAIA may reach the user. */
export interface PreferencesApi {
  fetchChannels: () => Promise<ChannelPreferences>;
  updateChannel: (
    channel: ChannelPlatform,
    enabled: boolean,
  ) => Promise<ChannelPreferences>;
  fetchChatChannelPriority: () => Promise<ChatChannelOrder>;
  updateChatChannelPriority: (
    priority: ChatChannelOrder["priority"],
  ) => Promise<ChatChannelOrder>;
  fetchQuietHours: () => Promise<QuietHours>;
  updateQuietHours: (hours: QuietHours) => Promise<QuietHours>;
}

/** The app's calls for the chat apps linked to the account. */
export interface PlatformLinksApi {
  fetch: () => Promise<GetPlatformLinksResponse>;
  connect: (
    platform: BotPlatform,
    phone?: string,
  ) => Promise<InitiatePlatformConnectResponse>;
  disconnect: (platform: BotPlatform) => Promise<DisconnectPlatformResponse>;
}

/** The part of React Query's client these writes need. */
export interface SettingsCache {
  cancelQueries: (filters: { queryKey: readonly string[] }) => Promise<void>;
  invalidateQueries: (filters: {
    queryKey: readonly string[];
  }) => Promise<void>;
  getQueryData: (queryKey: readonly string[]) => unknown;
  setQueryData: (queryKey: readonly string[], data: unknown) => unknown;
}

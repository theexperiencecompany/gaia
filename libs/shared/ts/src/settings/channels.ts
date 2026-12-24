import type { ChannelPreferences } from "../api/generated";
import { NOTIFICATION_CHANNEL_LABELS } from "../constants/channels";
import type { ChannelPlatform } from "../types/notification";
import type { PreferencesApi, SettingsCache } from "./ports";
import { settingsKeys } from "./queries";

export interface ChannelToggle {
  channel: ChannelPlatform;
  enabled: boolean;
}

interface ChannelTogglePorts {
  api: Pick<PreferencesApi, "updateChannel">;
  cache: SettingsCache;
  onError: (message: string) => void;
}

/** A channel switch flips at once and goes back if the save fails. */
export function channelToggleMutation({
  api,
  cache,
  onError,
}: ChannelTogglePorts) {
  const queryKey = settingsKeys.channels;
  return {
    mutationFn: ({ channel, enabled }: ChannelToggle) =>
      api.updateChannel(channel, enabled),
    onMutate: async ({ channel, enabled }: ChannelToggle) => {
      await cache.cancelQueries({ queryKey });
      const previous = cache.getQueryData(queryKey) as
        | ChannelPreferences
        | undefined;
      if (previous)
        cache.setQueryData(queryKey, { ...previous, [channel]: enabled });
      return { previous };
    },
    onError: (
      _error: unknown,
      { channel }: ChannelToggle,
      context: { previous: ChannelPreferences | undefined } | undefined,
    ) => {
      cache.setQueryData(queryKey, context?.previous);
      onError(
        `Couldn't update ${NOTIFICATION_CHANNEL_LABELS[channel]} notifications`,
      );
    },
    onSuccess: (stored: ChannelPreferences) => {
      cache.setQueryData(queryKey, stored);
    },
  };
}

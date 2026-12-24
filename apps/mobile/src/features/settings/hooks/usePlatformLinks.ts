import { BOT_PLATFORM_LABELS } from "@gaia/shared/constants/channels";
import type { BotPlatform } from "@gaia/shared/constants/platforms";
import {
  disconnectPlatformMutation,
  platformLinksOptions,
} from "@gaia/shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner-native";
import { platformLinksApi } from "../settings-api";

const describe = (error: unknown) =>
  error instanceof Error ? { description: error.message } : undefined;

export function usePlatformLinks() {
  const cache = useQueryClient();
  const query = useQuery(platformLinksOptions(platformLinksApi));
  const { mutate: disconnect } = useMutation(
    disconnectPlatformMutation({
      api: platformLinksApi,
      cache,
      onSuccess: (message) => toast.success(message),
      onError: (message, error) => toast.error(message, describe(error)),
    }),
  );
  const connection = useMutation({
    mutationFn: ({
      platform,
      phone,
    }: {
      platform: BotPlatform;
      phone?: string;
    }) => platformLinksApi.connect(platform, phone),
    onError: (error, { platform }) =>
      toast.error(
        `Couldn't connect ${BOT_PLATFORM_LABELS[platform]}`,
        describe(error),
      ),
  });
  return {
    ...query,
    links: query.data?.platform_links,
    disconnect,
    connection,
  };
}

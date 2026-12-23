import {
  channelPreferencesOptions,
  channelToggleMutation,
} from "@gaia/shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner-native";
import { preferencesApi } from "../settings-api";

export function useChannelPreferences() {
  const cache = useQueryClient();
  const query = useQuery(channelPreferencesOptions(preferencesApi));
  const { mutate } = useMutation(
    channelToggleMutation({
      api: preferencesApi,
      cache,
      onError: (message) => toast.error(message),
    }),
  );
  return { ...query, toggle: mutate };
}

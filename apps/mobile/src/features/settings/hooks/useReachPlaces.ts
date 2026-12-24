import { BOT_PLATFORM_IDS } from "@gaia/shared/constants/platforms";
import {
  chatChannelOrderMutation,
  chatChannelPriorityOptions,
  type ReachPlace,
  readPlatformLink,
  usableInPriorityOrder,
  usablePlaces,
  withPlaceFirst,
} from "@gaia/shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner-native";
import { preferencesApi } from "../settings-api";
import { usePlatformLinks } from "./usePlatformLinks";

/** The places GAIA can message the user, the one it uses first; null until they are known. */
export function useReachPlaces() {
  const cache = useQueryClient();
  const { links } = usePlatformLinks();
  const { data: order } = useQuery(chatChannelPriorityOptions(preferencesApi));
  const { mutate } = useMutation(
    chatChannelOrderMutation({
      api: preferencesApi,
      cache,
      onError: (message) => toast.error(message),
    }),
  );
  if (!order || !links) return { places: null, putFirst: () => undefined };
  const usable = usablePlaces(
    order,
    BOT_PLATFORM_IDS.filter((id) => readPlatformLink(links, id).isLinked),
  );
  return {
    places: usableInPriorityOrder(order.priority, usable),
    putFirst: (place: ReachPlace) =>
      mutate({
        ...order,
        priority: withPlaceFirst(order.priority, usable, place),
      }),
  };
}

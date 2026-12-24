"use client";

import type { NotificationChannel } from "@shared/api/generated";
import { useQuery } from "@tanstack/react-query";
import { NOTIFICATION_PLATFORMS } from "@/features/notification/constants";
import { platformLinksQuery } from "@/features/settings/api/platformLinksApi";
import { chatChannelPriorityQuery } from "@/features/settings/api/preferencesApi";
import {
  usableInPriorityOrder,
  usablePlaces,
} from "@/features/settings/utils/chatChannelOrder";

/**
 * Where a task's results can be sent, in the user's own order: their linked chat
 * apps and their phone. A saved place they can't be reached on any more stays in
 * the list, so it can be seen and changed.
 */
export function useSendPlaces(
  saved: NotificationChannel | undefined,
): NotificationChannel[] {
  const { data: links } = useQuery(platformLinksQuery());
  const { data: order } = useQuery(chatChannelPriorityQuery());
  const linked = NOTIFICATION_PLATFORMS.filter(
    (platform) => links?.platform_links?.[platform]?.platformUserId != null,
  );
  const places: NotificationChannel[] = order
    ? usableInPriorityOrder(order.priority, usablePlaces(order, linked))
    : linked;
  return saved && !places.includes(saved) ? [...places, saved] : places;
}

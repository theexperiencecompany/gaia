import type { ChannelPlatform } from "@gaia/shared/types";
import type {
  ChatChannelOrder,
  EmailTopicPreferences,
  QuietHours,
} from "@shared/api/generated";
import {
  channelPreferencesOptions,
  chatChannelPriorityOptions,
  quietHoursOptions,
} from "@shared/settings/queries";
import { queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/typed";

/** Where and when GAIA may reach the user: channels, the place it uses first, quiet hours. */
export const preferencesApi = {
  fetchChannels: () =>
    api.get("/api/v1/notifications/preferences/channels", { silent: true }),

  // Echoes back every channel's stored state; silent so the switch rolls back and words its own toast.
  updateChannel: (channel: ChannelPlatform, enabled: boolean) =>
    api.put("/api/v1/notifications/preferences/channels", {
      body: { [channel]: enabled },
      silent: true,
    }),

  fetchEmailTopics: () =>
    api.get("/api/v1/notifications/preferences/email-topics", { silent: true }),

  // Echoes back every topic's stored state; silent so the switch rolls back and words its own toast.
  updateEmailTopic: (topic: keyof EmailTopicPreferences, enabled: boolean) =>
    api.put("/api/v1/notifications/preferences/email-topics", {
      body: { [topic]: enabled },
      silent: true,
    }),

  // The order GAIA picks the one place it reaches the user on.
  fetchChatChannelPriority: () =>
    api.get("/api/v1/user/chat-channel-priority", { silent: true }),

  // Echoes back what was stored: duplicates are collapsed server-side.
  updateChatChannelPriority: (priority: ChatChannelOrder["priority"]) =>
    api.patch("/api/v1/user/chat-channel-priority", {
      body: { priority },
      silent: true,
    }),

  fetchQuietHours: () => api.get("/api/v1/user/quiet-hours", { silent: true }),

  // Echoes back what was stored.
  updateQuietHours: (hours: QuietHours) =>
    api.patch("/api/v1/user/quiet-hours", {
      body: hours,
      errorMessage: "Couldn't save your quiet hours",
    }),
};

export const channelPreferencesQuery = () =>
  queryOptions(channelPreferencesOptions(preferencesApi));

export const chatChannelPriorityQuery = () =>
  queryOptions(chatChannelPriorityOptions(preferencesApi));

export const emailTopicsQuery = () =>
  queryOptions({
    queryKey: ["user", "email-topics"],
    queryFn: preferencesApi.fetchEmailTopics,
  });

export const quietHoursQuery = () =>
  queryOptions(quietHoursOptions(preferencesApi));

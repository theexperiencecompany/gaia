import type {
  ChannelPreferences,
  DisconnectPlatformResponse,
  GetPlatformLinksResponse,
  InitiatePlatformConnectResponse,
  QuietHours,
  UserSubscriptionStatus,
} from "@gaia/shared/api/generated";
import type { PlatformLinksApi, PreferencesApi } from "@gaia/shared/settings";
import { api } from "@/lib/api";

const CHANNELS_PATH = "/notifications/preferences/channels";

export const preferencesApi: PreferencesApi = {
  fetchChannels: () => api.get<ChannelPreferences>(CHANNELS_PATH),
  updateChannel: (channel, enabled) =>
    api.put<ChannelPreferences>(CHANNELS_PATH, { [channel]: enabled }),
  fetchQuietHours: () => api.get<QuietHours>("/user/quiet-hours"),
  updateQuietHours: (hours) =>
    api.patch<QuietHours>("/user/quiet-hours", hours),
};

export const platformLinksApi: PlatformLinksApi = {
  fetch: () => api.get<GetPlatformLinksResponse>("/platform-links"),
  connect: (platform, phone) =>
    api.post<InitiatePlatformConnectResponse>(
      `/platform-links/${platform}/connect`,
      phone ? { phone } : {},
    ),
  disconnect: (platform) =>
    api.delete<DisconnectPlatformResponse>(`/platform-links/${platform}`),
};

export const subscriptionStatusQuery = {
  queryKey: ["user", "subscription-status"],
  queryFn: () =>
    api.get<UserSubscriptionStatus>("/payments/subscription-status"),
};

export const planName = ({ current_plan, plan_type }: UserSubscriptionStatus) =>
  current_plan?.name || (plan_type === "pro" ? "GAIA Pro" : "GAIA Free");

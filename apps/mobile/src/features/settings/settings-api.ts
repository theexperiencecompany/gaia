import type {
  AccountDeletionStarted,
  AccountDeletionStatus,
  AuthenticatedUserResponse,
  BriefingScheduleState,
  ChannelPreferences,
  ChatChannelOrder,
  DisconnectPlatformResponse,
  GetPlatformLinksResponse,
  InitiatePlatformConnectResponse,
  InstructionsResponse,
  MemoryListResponse,
  MemorySearchResult,
  OnboardingPreferences,
  PersonalizationResponse,
  PostmarksResponse,
  QrDevicesResponse,
  QuietHours,
  SkillListResponse,
  SkillTargetsResponse,
  UpdateInstructionsRequest,
  UserSubscriptionStatus,
  UserUpdateResponse,
} from "@gaia/shared/api/generated";
import type {
  AccountDeletionApi,
  BriefingScheduleApi,
  MemoryListApi,
  PlatformLinksApi,
  PreferencesApi,
  SkillsApi,
} from "@gaia/shared/settings";
import type { UsageActivity, UsageSummary } from "@gaia/shared/types";
import { api, type UploadedFile } from "@/lib/api";

const CHANNELS_PATH = "/notifications/preferences/channels";

export const preferencesApi: PreferencesApi = {
  fetchChannels: () => api.get<ChannelPreferences>(CHANNELS_PATH),
  updateChannel: (channel, enabled) =>
    api.put<ChannelPreferences>(CHANNELS_PATH, { [channel]: enabled }),
  fetchChatChannelPriority: () =>
    api.get<ChatChannelOrder>("/user/chat-channel-priority"),
  updateChatChannelPriority: (priority) =>
    api.patch<ChatChannelOrder>("/user/chat-channel-priority", { priority }),
  fetchQuietHours: () => api.get<QuietHours>("/user/quiet-hours"),
  updateQuietHours: (hours) =>
    api.patch<QuietHours>("/user/quiet-hours", hours),
};

export const postmarksQuery = {
  queryKey: ["briefings", "postmarks"],
  queryFn: () => api.get<PostmarksResponse>("/briefings/postmarks"),
};

export const briefingApi: BriefingScheduleApi = {
  fetchSchedule: () => api.get<BriefingScheduleState>("/briefings/schedule"),
  updateSchedule: (update) =>
    api.put<BriefingScheduleState>("/briefings/schedule", update),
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

export const profileApi = {
  updateName: (name: string) =>
    api.patch("/user/me", undefined, { form: { name } }),
  updatePicture: (picture: UploadedFile) =>
    api.patch<UserUpdateResponse>("/user/me", undefined, {
      form: { picture },
    }),
  updateTimezone: (timezone: string) =>
    api.patch("/user/timezone", undefined, { form: { timezone } }),
  updatePreferences: (preferences: OnboardingPreferences) =>
    api.patch("/onboarding/preferences", preferences),
  unlinkPhone: (id: string) => api.delete(`/mobile-auth/devices/${id}`),
};

export const accountDeletionApi: AccountDeletionApi = {
  fetch: () => api.get<AccountDeletionStatus>("/user/deletion"),
  request: () =>
    api.post<AccountDeletionStarted>("/user/deletion", { confirm: "DELETE" }),
  restore: () => api.delete("/user/deletion"),
};

export const profileCardQuery = {
  queryKey: ["user", "profile-card"],
  queryFn: () =>
    api.get<PersonalizationResponse>("/onboarding/personalization"),
};

export const usageQuery = {
  queryKey: ["usage", "summary"],
  queryFn: () => api.get<UsageSummary>("/usage/summary"),
};

const ACTIVITY_DAYS = 365;

export const activityQuery = {
  queryKey: ["usage", "activity"],
  queryFn: () =>
    api.get<UsageActivity>(`/usage/activity?days=${ACTIVITY_DAYS}`),
};

export const accountQuery = {
  queryKey: ["user", "me"],
  queryFn: () =>
    api.get<AuthenticatedUserResponse>("/user/me", { timeoutMs: 10_000 }),
};

export const linkedPhonesQuery = {
  queryKey: ["user", "linked-phones"],
  queryFn: async () =>
    (await api.get<QrDevicesResponse>("/mobile-auth/devices")).devices,
};

export const instructionsApi = {
  update: (scope: string, body: UpdateInstructionsRequest) =>
    api.put<InstructionsResponse>(`/instructions/${scope}`, body),
};

export const instructionsQuery = (scope: string) => ({
  queryKey: ["instructions", scope],
  queryFn: () => api.get<InstructionsResponse>(`/instructions/${scope}`),
});

export const memoryApi: MemoryListApi & {
  create: (content: string) => Promise<unknown>;
  update: (id: string, content: string) => Promise<unknown>;
  forget: (id: string) => Promise<unknown>;
} = {
  listMemories: ({ page, page_size }) =>
    api.get<MemoryListResponse>(`/memory?page=${page}&page_size=${page_size}`),
  searchMemories: (query) =>
    api.get<MemorySearchResult>(
      `/memory/search?limit=20&q=${encodeURIComponent(query)}`,
    ),
  create: (content) => api.post("/memory", { content }),
  update: (id, content) => api.patch(`/memory/${id}`, { content }),
  forget: (id) => api.delete(`/memory/${id}`),
};

export const skillsApi: SkillsApi = {
  listSkills: () => api.get<SkillListResponse>("/skills"),
  listTargets: () => api.get<SkillTargetsResponse>("/skills/targets"),
  enableSkill: (id) => api.patch(`/skills/${id}/enable`),
  disableSkill: (id) => api.patch(`/skills/${id}/disable`),
  deleteSkill: (id) => api.delete(`/skills/${id}`),
};

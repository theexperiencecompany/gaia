/**
 * The shared tool-card contract for web and mobile.
 *
 * One registry lists every card the API can publish (plus the legacy cards
 * stored history still holds), with its human label, group and whether the
 * server folds several calls into one list (`GROUPED_TOOL_CARDS` in
 * apps/api/app/constants/chat.py). Alongside it live the pure folds that turn
 * a card's timeline payload into the shape a renderer draws: flattening
 * grouped mail batches, merging search results, bucketing Reddit entries and
 * de-duplicating integrations, rate limits and device approvals.
 *
 * Both render maps (apps/web/.../TextBubble/ToolRenderers.tsx and
 * apps/mobile/.../tool-cards/renderers.tsx) read from this module, so card
 * names, labels and data handling have one owner; only the visual components
 * differ per platform. Type-only imports keep this file free of React, DOM
 * and React Native.
 */

import type { ApprovalRequestData } from "./approvals";
import type {
  ArtifactData,
  CalendarDeleteOptions,
  CalendarEditOptions,
  CalendarFetchData,
  CalendarListFetchData,
  ContactData,
  EmailComposeData,
  EmailFetchData,
  EmailSentData,
  PeopleSearchData,
  RateLimitData,
  RedditCommentCreatedData,
  RedditCommentData,
  RedditData,
  RedditPostCreatedData,
  RedditPostData,
  RedditSearchData,
  SearchResults,
  SharedMemoryData,
} from "./types";

export type ToolCardGroup =
  | "search"
  | "weather"
  | "mail"
  | "calendar"
  | "productivity"
  | "social"
  | "automation"
  | "integrations"
  | "desktop"
  | "approval"
  | "artifacts"
  | "memory"
  | "ui"
  | "internal";

export interface ToolCardDefinition {
  /** Short human name, used for fallbacks, group headers and audit tables. */
  label: string;
  group: ToolCardGroup;
  /** True when the server folds several calls into a list of call payloads. */
  grouped: boolean;
  /** True for entries the step thread draws itself instead of a stand-alone card. */
  internal?: boolean;
}

/**
 * Every tool card name known to either client. `grouped` mirrors the server's
 * GROUPED_TOOL_CARDS; `internal` marks the two entries the timeline folds into
 * steps rather than cards.
 */
export const TOOL_CARD_DEFINITIONS = {
  // Search & research
  search_results: { label: "Search results", group: "search", grouped: true },
  deep_research_results: {
    label: "Deep research",
    group: "search",
    grouped: false,
  },

  // Weather
  weather_data: { label: "Weather", group: "weather", grouped: false },

  // Desktop & browser
  screenshot_data: {
    label: "Screen capture",
    group: "desktop",
    grouped: false,
  },
  browser_task_data: {
    label: "Browser task",
    group: "desktop",
    grouped: true,
  },

  // Mail, contacts & people
  email_thread_data: { label: "Email thread", group: "mail", grouped: false },
  email_fetch_data: { label: "Inbox", group: "mail", grouped: true },
  email_compose_data: { label: "Draft email", group: "mail", grouped: true },
  email_sent_data: { label: "Sent email", group: "mail", grouped: true },
  contacts_data: { label: "Contacts", group: "mail", grouped: false },
  people_search_data: { label: "People", group: "mail", grouped: false },

  // Calendar
  calendar_options: {
    label: "Calendar events",
    group: "calendar",
    grouped: false,
  },
  calendar_delete_options: {
    label: "Delete events",
    group: "calendar",
    grouped: false,
  },
  calendar_edit_options: {
    label: "Edit events",
    group: "calendar",
    grouped: false,
  },
  calendar_fetch_data: { label: "Calendar", group: "calendar", grouped: false },
  calendar_list_fetch_data: {
    label: "Calendars",
    group: "calendar",
    grouped: false,
  },

  // Productivity
  support_ticket_data: {
    label: "Support tickets",
    group: "productivity",
    grouped: false,
  },
  google_docs_data: {
    label: "Google Docs",
    group: "productivity",
    grouped: false,
  },
  code_data: { label: "Code", group: "productivity", grouped: false },
  artifact_data: { label: "Files", group: "artifacts", grouped: true },
  artifact_done: { label: "Artifact", group: "artifacts", grouped: false },
  todo_data: { label: "Todos", group: "productivity", grouped: false },
  todo_progress: {
    label: "Task progress",
    group: "productivity",
    grouped: false,
  },
  notification_data: {
    label: "Notifications",
    group: "productivity",
    grouped: false,
  },
  send_notification_data: {
    label: "Notification sent",
    group: "productivity",
    grouped: false,
  },
  briefing_data: { label: "Briefing", group: "productivity", grouped: false },

  // Integrations & connectivity
  connect_options: {
    label: "Connect options",
    group: "integrations",
    grouped: false,
  },
  integration_connection_required: {
    label: "Connection needed",
    group: "integrations",
    grouped: true,
  },
  integration_list_data: {
    label: "Suggested integrations",
    group: "integrations",
    grouped: true,
  },
  connection_status_data: {
    label: "Connection status",
    group: "integrations",
    grouped: false,
  },

  // Devices
  device_onboarding_required: {
    label: "Link a device",
    group: "desktop",
    grouped: false,
  },
  device_approval_required: {
    label: "Approve device",
    group: "desktop",
    grouped: true,
  },

  // Social
  twitter_search_data: { label: "X search", group: "social", grouped: false },
  twitter_user_data: { label: "X profiles", group: "social", grouped: false },
  reddit_data: { label: "Reddit", group: "social", grouped: true },

  // Automation
  workflow_draft: {
    label: "Workflow draft",
    group: "automation",
    grouped: false,
  },
  workflow_created: {
    label: "Workflow created",
    group: "automation",
    grouped: false,
  },

  // Memory
  memory_data: { label: "Memory", group: "memory", grouped: true },

  // Interactive & approvals
  mcp_app: { label: "App", group: "ui", grouped: false },
  rate_limit_data: { label: "Plan limit", group: "approval", grouped: true },
  approval_request: { label: "Approval", group: "approval", grouped: true },

  // Internal timeline entries (never rendered as stand-alone cards)
  tool_calls_data: {
    label: "Tool calls",
    group: "internal",
    grouped: false,
    internal: true,
  },
  subagent_group: {
    label: "Subagents",
    group: "internal",
    grouped: false,
    internal: true,
  },
} as const satisfies Record<string, ToolCardDefinition>;

export type ToolCardName = keyof typeof TOOL_CARD_DEFINITIONS;
export type TimelineToolCardName = Exclude<
  ToolCardName,
  "tool_calls_data" | "subagent_group"
>;

const DEFINITIONS_BY_NAME: Record<string, ToolCardDefinition> =
  TOOL_CARD_DEFINITIONS;

/** Registry entry for a card name, or undefined for an unknown tool. */
export function toolCardDefinition(
  toolName: string,
): ToolCardDefinition | undefined {
  return DEFINITIONS_BY_NAME[toolName];
}

/** Human label for a card: its registry label, or a readable fallback. */
export function toolCardLabel(toolName: string): string {
  const definition = toolCardDefinition(toolName);
  if (definition) return definition.label;
  return toolName
    .replace(/_data$/, "")
    .replace(/_options$/, "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

/** True when the server delivers this card's data as a list of call payloads. */
export function isGroupedToolCard(toolName: string): boolean {
  return toolCardDefinition(toolName)?.grouped ?? false;
}

/** Content-derived list keys, de-duplicated with an occurrence suffix. */
export function stableItemKeys<T>(
  items: readonly T[],
  keyOf: (item: T) => string,
): string[] {
  const counts = new Map<string, number>();
  return items.map((item) => {
    const base = keyOf(item);
    const count = counts.get(base) ?? 0;
    counts.set(base, count + 1);
    return count === 0 ? base : `${base}-${count}`;
  });
}

/**
 * The card's items, however the server delivered them: a single payload, a
 * list of payloads (grouped card), or a list of per-call lists (grouped card
 * whose payload is itself a list, such as email_fetch_data). One level is
 * flattened; payload objects keep their own arrays untouched.
 */
export function toolCardItems<T>(data: unknown): T[] {
  if (data == null) return [];
  const items = Array.isArray(data) ? data.flat(1) : [data];
  return items.filter((item) => item != null) as T[];
}

/** Keep the first item for each key (shared de-dupe for folded cards). */
export function dedupeBy<T>(
  items: readonly T[],
  keyOf: (item: T) => string,
): T[] {
  const seen = new Set<string>();
  const unique: T[] = [];
  for (const item of items) {
    const key = keyOf(item);
    if (seen.has(key)) continue;
    seen.add(key);
    unique.push(item);
  }
  return unique;
}

// ---------------------------------------------------------------------------
// Folds — the canonical shape each grouped card renders from
// ---------------------------------------------------------------------------

/** Merge every search call in a turn, de-duplicating by URL across tabs. */
export function mergeSearchResults<
  W = NonNullable<SearchResults["web"]>[number],
  N = NonNullable<SearchResults["news"]>[number],
>(data: unknown): { web: W[]; images: string[]; news: N[] } {
  const seen = new Set<string>();
  const push = <T>(
    items: readonly T[] | null | undefined,
    keyOf: (item: T) => string,
    target: T[],
  ) => {
    for (const item of items ?? []) {
      const key = keyOf(item);
      if (seen.has(key)) continue;
      seen.add(key);
      target.push(item);
    }
  };
  const web: W[] = [];
  const images: string[] = [];
  const news: N[] = [];
  const batches = toolCardItems<{
    web?: W[];
    images?: string[];
    news?: N[];
  }>(data);
  for (const batch of batches) {
    push(
      batch.web,
      (result: W) => (result as { url?: string }).url ?? JSON.stringify(result),
      web,
    );
    push(batch.images, (image) => image, images);
    push(
      batch.news,
      (result: N) => (result as { url?: string }).url ?? JSON.stringify(result),
      news,
    );
  }
  return { web, images, news };
}

export interface RedditGroups<
  TSearch = RedditSearchData,
  TPost = RedditPostData,
  TComment = RedditCommentData,
  TPostCreated = RedditPostCreatedData,
  TCommentCreated = RedditCommentCreatedData,
> {
  search: TSearch[];
  post: TPost[];
  comments: TComment[];
  post_created: TPostCreated[];
  comment_created: TCommentCreated[];
}

/** Bucket a turn's reddit_data calls by kind: searches, posts, comments, creations. */
export function groupRedditData<
  TSearch = RedditSearchData,
  TPost = RedditPostData,
  TComment = RedditCommentData,
  TPostCreated = RedditPostCreatedData,
  TCommentCreated = RedditCommentCreatedData,
>(
  data: unknown,
): RedditGroups<TSearch, TPost, TComment, TPostCreated, TCommentCreated> {
  const groups: RedditGroups<
    TSearch,
    TPost,
    TComment,
    TPostCreated,
    TCommentCreated
  > = {
    search: [],
    post: [],
    comments: [],
    post_created: [],
    comment_created: [],
  };
  for (const entry of toolCardItems<RedditData>(data)) {
    if (entry.type === "search") {
      groups.search.push(...((entry.posts ?? []) as TSearch[]));
    } else if (entry.type === "post" && entry.post) {
      groups.post.push(entry.post as TPost);
    } else if (entry.type === "comments") {
      groups.comments.push(...((entry.comments ?? []) as TComment[]));
    } else if (entry.type === "post_created" && entry.data) {
      groups.post_created.push(entry.data as TPostCreated);
    } else if (entry.type === "comment_created" && entry.data) {
      groups.comment_created.push(entry.data as TCommentCreated);
    }
  }
  return groups;
}

/** One prompt per integration a turn asks to connect (deduped by integration_id). */
export function readIntegrationConnections<
  T extends { integration_id: string },
>(data: unknown): T[] {
  return dedupeBy(toolCardItems<T>(data), (item) => item.integration_id);
}

export interface IntegrationListPayload<
  TSuggested = { id: string },
  TIntegration = unknown,
> {
  hasSuggestions: boolean;
  message?: string;
  suggested: TSuggested[];
  integrations: TIntegration[];
}

/** Fold every integration_list_data call in a turn into one list, deduping suggestions by id. */
export function mergeIntegrationList<
  TSuggested extends { id: string } = { id: string },
  TIntegration = unknown,
>(data: unknown): IntegrationListPayload<TSuggested, TIntegration> {
  const seen = new Set<string>();
  const suggested: TSuggested[] = [];
  const integrations: TIntegration[] = [];
  let message: string | undefined;
  let hasSuggestions = false;
  for (const item of toolCardItems<{
    hasSuggestions?: boolean;
    message?: string;
    suggested?: TSuggested[];
    integrations?: TIntegration[];
  }>(data)) {
    if (item.hasSuggestions) hasSuggestions = true;
    if (message === undefined && item.message) message = item.message;
    for (const suggestion of item.suggested ?? []) {
      if (seen.has(suggestion.id)) continue;
      seen.add(suggestion.id);
      suggested.push(suggestion);
    }
    if (item.integrations) integrations.push(...item.integrations);
  }
  return {
    hasSuggestions: hasSuggestions || suggested.length > 0,
    message,
    suggested,
    integrations,
  };
}

/** One rate-limit notice per feature (a resumed stream can repeat the same one). */
export function readRateLimits<T = RateLimitData>(data: unknown): T[] {
  return dedupeBy(
    toolCardItems<T & { feature?: string }>(data),
    (item) => item.feature || "unknown",
  ) as unknown as T[];
}

/** One approval prompt per pairing code. */
export function readDeviceApprovals<T extends { code: string }>(
  data: unknown,
): T[] {
  return dedupeBy(toolCardItems<T>(data), (item) => item.code);
}

/** Memory actions in a turn: several calls fold into one stacked card. */
export function readMemoryItems<T = SharedMemoryData>(data: unknown): T[] {
  return toolCardItems<T>(data);
}

/** The memory card's headline count: the newest call's count, else the number of calls. */
export function memoryItemCount(data: unknown): number | undefined {
  const items = toolCardItems<{ count?: number }>(data);
  for (let i = items.length - 1; i >= 0; i--) {
    const count = items[i].count;
    if (typeof count === "number" && count > 0) return count;
  }
  return items.length > 1 ? items.length : undefined;
}

/** HIL approval requests in a turn, one card each. */
export function readApprovalRequests<T = ApprovalRequestData>(
  data: unknown,
): T[] {
  return toolCardItems<T>(data);
}

/** Flat mail/compose/sent batches: every call's emails in arrival order. */
export function readEmailCompose(data: unknown): EmailComposeData[] {
  return toolCardItems<EmailComposeData>(data);
}

export function readEmailSent(data: unknown): EmailSentData[] {
  return toolCardItems<EmailSentData>(data);
}

export function readEmailFetch(data: unknown): EmailFetchData[] {
  return toolCardItems<EmailFetchData>(data);
}

/** Flat contact, people, calendar, ticket, social and artifact lists. */
export function readContacts(data: unknown): ContactData[] {
  return toolCardItems<ContactData>(data);
}

export function readPeopleSearch(data: unknown): PeopleSearchData[] {
  return toolCardItems<PeopleSearchData>(data);
}

export function readCalendarFetch(data: unknown): CalendarFetchData[] {
  return toolCardItems<CalendarFetchData>(data);
}

export function readCalendarListFetch(data: unknown): CalendarListFetchData[] {
  return toolCardItems<CalendarListFetchData>(data);
}

export function readCalendarDeleteOptions(
  data: unknown,
): CalendarDeleteOptions[] {
  return toolCardItems<CalendarDeleteOptions>(data);
}

export function readCalendarEditOptions(data: unknown): CalendarEditOptions[] {
  return toolCardItems<CalendarEditOptions>(data);
}

export function readArtifactData(data: unknown): ArtifactData[] {
  return toolCardItems<ArtifactData>(data);
}

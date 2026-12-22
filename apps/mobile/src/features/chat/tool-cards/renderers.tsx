import type {
  ApprovalRequestData,
  ArtifactData,
  CodeData,
  RateLimitData,
  RedditData,
  SearchResults,
  TodoProgressData,
  TwitterSearchData,
  TwitterUserData,
  WeatherData,
  WorkflowCreatedData,
  WorkflowDraftData,
} from "@gaia/shared";
import {
  memoryItemCount,
  mergeIntegrationList,
  mergeSearchResults,
  readApprovalRequests,
  readArtifactData,
  readCalendarDeleteOptions,
  readCalendarEditOptions,
  readCalendarFetch,
  readCalendarListFetch,
  readContacts,
  readEmailCompose,
  readEmailFetch,
  readEmailSent,
  readIntegrationConnections,
  readPeopleSearch,
  readRateLimits,
  stableItemKeys,
  toolCardItems,
  toolCardLabel,
} from "@gaia/shared/chat";
import React from "react";
import { View } from "react-native";
import { Brain02Icon, PuzzleIcon } from "@/components/icons";
import { Text } from "@/components/ui/text";

import { ApprovalRequestCard } from "../components/chat/approval-request-card";
import { EmailComposeCard } from "../components/chat/email-compose-card";
import { ToolCardHeader } from "./primitives/tool-card-header";
import { ToolCardShell } from "./primitives/tool-card-shell";
import type { EmailComposeData, ToolDataEntry } from "./registry";
import {
  ArtifactCard,
  CalendarDeleteCard,
  type CalendarDeleteOption,
  CalendarEditCard,
  type CalendarEditOption,
  CalendarFetchCard,
  type CalendarFetchItem,
  CalendarListFetchCard,
  type CalendarListFetchItem,
  type CalendarOption,
  CalendarOptionsCard,
  CodeExecutionCard,
  ConnectionStatusCard,
  type ConnectionStatusData,
  type ContactData,
  ContactListCard,
  DeepResearchCard,
  type DeepResearchResults,
  EmailFetchCard,
  type EmailFetchItem,
  EmailSentCard,
  EmailThreadCard,
  type EmailThreadData,
  GoogleDocsCard,
  type GoogleDocsData,
  IntegrationConnectionCard,
  type IntegrationConnectionData,
  IntegrationListCard,
  type IntegrationListData,
  MCPAppCard,
  NotificationCard,
  type NotificationData,
  PeopleSearchCard,
  type PeopleSearchData,
  RateLimitCard,
  RedditCard,
  SearchResultsCard,
  SupportTicketCard,
  type SupportTicketData,
  TodoCard,
  type TodoData,
  TodoProgressCard,
  TwitterSearchCard,
  TwitterUserCard,
  WeatherCard,
  WorkflowCreatedCard,
  WorkflowDraftCard,
} from "./tool-cards";

type CardRenderer = (data: unknown, baseKey: string) => React.ReactNode;

/** Render a list of cards keyed by content (de-duplicated with a suffix). */
function listOf<T>(
  items: readonly T[],
  keyOf: (item: T) => string,
  render: (item: T, key: string) => React.ReactNode,
  baseKey: string,
): React.ReactNode {
  const keys = stableItemKeys(items, keyOf);
  return (
    <React.Fragment key={baseKey}>
      {items.map((item, index) => render(item, keys[index]))}
    </React.Fragment>
  );
}

/**
 * Last resort for a card this build cannot draw yet: keep its place in the
 * thread with a readable label from the shared registry instead of dropping it.
 */
export function ToolFallbackCard({
  toolName,
  baseKey,
}: {
  toolName: string;
  baseKey: string;
}) {
  return (
    <ToolCardShell key={baseKey}>
      <ToolCardHeader
        icon={PuzzleIcon}
        iconColor="#9fb0c7"
        title={toolCardLabel(toolName)}
      />
      <Text className="text-muted px-1 pb-1 text-xs">
        Not available on mobile yet.
      </Text>
    </ToolCardShell>
  );
}

/**
 * Registry of mobile card renderers. Data shapes come from the shared folds in
 * `@gaia/shared/chat` — the same folds web uses — so grouping, flattening,
 * merging and de-duplication are not re-implemented per card or per platform.
 */
export const TOOL_RENDERERS: Record<string, CardRenderer> = {
  email_compose_data: (data, baseKey) =>
    listOf(
      readEmailCompose(data),
      (email) => email.subject || email.to?.join("-") || "draft",
      (email, key) => (
        <EmailComposeCard key={key} data={email as EmailComposeData} />
      ),
      baseKey,
    ),

  email_sent_data: (data, baseKey) =>
    listOf(
      readEmailSent(data),
      (email) =>
        ("message_id" in email &&
          typeof email.message_id === "string" &&
          email.message_id) ||
        email.subject ||
        "sent",
      (email, key) => <EmailSentCard key={key} data={email} />,
      baseKey,
    ),

  email_thread_data: (data, baseKey) => (
    <EmailThreadCard key={baseKey} data={data as EmailThreadData} />
  ),

  email_fetch_data: (data, baseKey) => (
    <EmailFetchCard
      key={baseKey}
      data={readEmailFetch(data) as unknown as EmailFetchItem[]}
    />
  ),

  // Legacy conversations restore this key (creation is now immediate); render
  // the card so old cards still show event details. Without onAdd handlers its
  // Confirm buttons are inert — display only, as before the renderer was dropped.
  calendar_options: (data, baseKey) => (
    <CalendarOptionsCard
      key={baseKey}
      data={toolCardItems<CalendarOption>(data)}
    />
  ),

  calendar_fetch_data: (data, baseKey) => (
    <CalendarFetchCard
      key={baseKey}
      data={readCalendarFetch(data) as unknown as CalendarFetchItem[]}
    />
  ),

  calendar_delete_options: (data, baseKey) => (
    <CalendarDeleteCard
      key={baseKey}
      data={
        readCalendarDeleteOptions(data) as unknown as CalendarDeleteOption[]
      }
    />
  ),

  calendar_edit_options: (data, baseKey) => (
    <CalendarEditCard
      key={baseKey}
      data={readCalendarEditOptions(data) as unknown as CalendarEditOption[]}
    />
  ),

  // Restored-history only: old conversations still carry this key, and a null
  // renderer left them blank. Read-only list, no draft or add flows (those
  // moved to HIL approvals by design).
  calendar_list_fetch_data: (data, baseKey) => (
    <CalendarListFetchCard
      key={baseKey}
      data={readCalendarListFetch(data) as unknown as CalendarListFetchItem[]}
    />
  ),

  weather_data: (data, baseKey) => (
    <WeatherCard key={baseKey} data={data as WeatherData} />
  ),

  search_results: (data, baseKey) => (
    <SearchResultsCard
      key={baseKey}
      data={mergeSearchResults(data) as unknown as SearchResults}
    />
  ),

  deep_research_results: (data, baseKey) => (
    <DeepResearchCard key={baseKey} data={data as DeepResearchResults} />
  ),

  contacts_data: (data, baseKey) => (
    <ContactListCard
      key={baseKey}
      data={readContacts(data) as unknown as ContactData[]}
    />
  ),

  people_search_data: (data, baseKey) => (
    <PeopleSearchCard
      key={baseKey}
      data={readPeopleSearch(data) as unknown as PeopleSearchData[]}
    />
  ),

  support_ticket_data: (data, baseKey) =>
    listOf(
      toolCardItems<SupportTicketData>(data),
      (ticket) => ticket.title || ticket.type || "ticket",
      (ticket, key) => <SupportTicketCard key={key} data={ticket} />,
      baseKey,
    ),

  notification_data: (data, baseKey) => (
    <NotificationCard key={baseKey} data={data as NotificationData} />
  ),

  todo_data: (data, baseKey) => (
    <TodoCard key={baseKey} data={data as TodoData} />
  ),

  google_docs_data: (data, baseKey) => (
    <GoogleDocsCard key={baseKey} data={data as GoogleDocsData} />
  ),

  code_data: (data, baseKey) => (
    <CodeExecutionCard key={baseKey} data={data as CodeData} />
  ),

  integration_connection_required: (data, baseKey) =>
    listOf(
      readIntegrationConnections<IntegrationConnectionData>(data),
      (item) => item.integration_id,
      (item, key) => <IntegrationConnectionCard key={key} data={item} />,
      baseKey,
    ),

  integration_list_data: (data, baseKey) => (
    <IntegrationListCard
      key={baseKey}
      data={
        mergeIntegrationList<
          NonNullable<IntegrationListData["suggested"]>[number],
          NonNullable<IntegrationListData["integrations"]>[number]
        >(data) as unknown as IntegrationListData
      }
    />
  ),

  twitter_search_data: (data, baseKey) => (
    <TwitterSearchCard key={baseKey} data={data as TwitterSearchData} />
  ),

  twitter_user_data: (data, baseKey) => (
    <TwitterUserCard
      key={baseKey}
      data={toolCardItems<TwitterUserData>(data)}
    />
  ),

  workflow_draft: (data, baseKey) => (
    <WorkflowDraftCard key={baseKey} data={data as WorkflowDraftData} />
  ),

  workflow_created: (data, baseKey) => (
    <WorkflowCreatedCard key={baseKey} data={data as WorkflowCreatedData} />
  ),

  connection_status_data: (data, baseKey) => (
    <ConnectionStatusCard key={baseKey} data={data as ConnectionStatusData} />
  ),

  rate_limit_data: (data, baseKey) =>
    listOf(
      readRateLimits<RateLimitData>(data),
      (item) => item.feature || "unknown",
      (item, key) => <RateLimitCard key={key} data={item} />,
      baseKey,
    ),

  artifact_data: (data, baseKey) => (
    <ArtifactCard
      key={baseKey}
      data={readArtifactData(data) as unknown as ArtifactData[]}
    />
  ),

  reddit_data: (data, baseKey) =>
    listOf(
      toolCardItems<RedditData>(data),
      (item) =>
        item.type === "post"
          ? (item.post?.id ?? "post")
          : item.type === "search"
            ? (item.posts?.[0]?.id ?? "search")
            : item.type === "comments"
              ? (item.comments?.[0]?.id ?? "comments")
              : (item.data?.id ?? item.type),
      (item, key) => <RedditCard key={key} data={item} />,
      baseKey,
    ),

  memory_data: (data, baseKey) => (
    <ToolCardShell key={baseKey}>
      <ToolCardHeader
        icon={Brain02Icon}
        iconColor="#a78bfa"
        title="Memory updated"
        count={memoryItemCount(data)}
      />
    </ToolCardShell>
  ),

  // mcp_app: rendered via MCPAppCard — shows a notice that interactive
  // rendering is web-only while keeping the result in conversation context.
  mcp_app: (data, baseKey) => <MCPAppCard key={baseKey} data={data} />,

  todo_progress: (data, baseKey) => (
    <TodoProgressCard
      key={baseKey}
      data={data as TodoProgressData}
      isStreaming
    />
  ),

  // HIL approval — pending→resolved updates replace it in place via
  // upsertApprovalToolData (shared turn accumulator / use-chat onToolData).
  approval_request: (data, baseKey) =>
    listOf(
      readApprovalRequests<ApprovalRequestData>(data),
      (item) => item.approval_id || "approval",
      (item, key) => <ApprovalRequestCard key={key} data={item} />,
      baseKey,
    ),
};

/**
 * Draw one timeline card: the registered renderer, or the labelled fallback so
 * nothing the server sends disappears silently.
 */
export function renderToolCard(
  toolName: string,
  data: unknown,
  baseKey: string,
): React.ReactNode {
  const renderer = TOOL_RENDERERS[toolName];
  if (renderer) return renderer(data, baseKey);
  return <ToolFallbackCard toolName={toolName} baseKey={baseKey} />;
}

interface ToolDataRendererProps {
  toolData?: ToolDataEntry[];
}

export function ToolDataRenderer({ toolData }: ToolDataRendererProps) {
  if (!toolData || toolData.length === 0) {
    return null;
  }

  return (
    <View className="flex-col w-full">
      {toolData.map((entry, index) => {
        const baseKey = `tool-${entry.tool_name}-${entry.timestamp || index}`;
        return (
          <React.Fragment key={baseKey}>
            {renderToolCard(entry.tool_name, entry.data, baseKey)}
          </React.Fragment>
        );
      })}
    </View>
  );
}

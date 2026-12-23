import { Box } from "@card-kit";
import { BriefMessage, McpApp } from "@card-kit/app";
import { Fragment, type ReactNode } from "react";
import type {
  DeviceApprovalCard as DeviceApproval,
  EmailSentDataCard,
  IntegrationConnectionData,
  SearchResultsData,
  SuggestedIntegrationCard,
  TwitterUserCard as TwitterUserData,
} from "../api/generated";
import { ArtifactCardDataSchema } from "../artifacts/schema";
import type { RenderedToolName, ToolDataMap } from "../chat";
import {
  groupRedditData,
  mergeIntegrationList,
  mergeSearchResults,
  readDeviceApprovals,
  readIntegrationConnections,
  readRateLimits,
  toolCardItems,
} from "../tool-utils/tool-cards";
import { ApprovalGroupCard } from "./ApprovalGroupCard";
import { ArtifactCard } from "./ArtifactCard";
import { BrowserTaskCard } from "./BrowserTaskCard";
import { CalendarDeleteCard } from "./CalendarDeleteCard";
import { CalendarEditCard } from "./CalendarEditCard";
import { CalendarListCard } from "./CalendarListCard";
import { CalendarNamesCard } from "./CalendarNamesCard";
import { CalendarOptionsCard } from "./CalendarOptionsCard";
import { CodeExecutionCard } from "./CodeExecutionCard";
import { ConnectOptionsCard } from "./ConnectOptionsCard";
import { ContactListCard } from "./ContactListCard";
import { DeepResearchCard } from "./DeepResearchCard";
import { DeviceApprovalCard } from "./DeviceApprovalCard";
import { DeviceOnboardingCard } from "./DeviceOnboardingCard";
import { EmailComposeCard } from "./EmailComposeCard";
import { EmailListCard } from "./EmailListCard";
import { EmailSentCard } from "./EmailSentCard";
import { EmailThreadCard } from "./EmailThreadCard";
import { FileListCard } from "./FileListCard";
import { GoogleDocsCard } from "./GoogleDocsCard";
import { IntegrationConnectCard } from "./IntegrationConnectCard";
import { IntegrationListCard } from "./IntegrationListCard";
import { MemoryCard } from "./MemoryCard";
import { NotificationListCard } from "./NotificationListCard";
import { PeopleSearchCard } from "./PeopleSearchCard";
import { RateLimitCard } from "./RateLimitCard";
import { RedditCommentCard } from "./RedditCommentCard";
import { RedditCreatedCard } from "./RedditCreatedCard";
import { RedditPostCard } from "./RedditPostCard";
import { RedditSearchCard } from "./RedditSearchCard";
import { ScreenshotCard } from "./ScreenshotCard";
import { SearchResultsCard } from "./SearchResultsCard";
import { SentNotificationCard } from "./SentNotificationCard";
import { SupportTicketCard } from "./SupportTicketCard";
import { TodoCard } from "./TodoCard";
import { TodoProgressCard } from "./TodoProgressCard";
import { TwitterSearchCard } from "./TwitterSearchCard";
import { TwitterUserCard } from "./TwitterUserCard";
import { WeatherCard } from "./WeatherCard";
import { WorkflowCreatedCard } from "./WorkflowCreatedCard";
import { WorkflowDraftCard } from "./WorkflowDraftCard";
import { draftFromLegacyCard } from "./workflow-draft";

/** What a renderer may know of its card beyond the data it draws. */
export interface ToolCardMeta {
  /** When the server emitted the card. */
  timestamp?: string | null;
  /** Whether the reply it belongs to is still being written. */
  isStreaming?: boolean;
}

export type ToolRenderers = {
  [K in RenderedToolName]: (
    data: ToolDataMap[K],
    card: ToolCardMeta,
  ) => ReactNode;
};

const sentEmailKey = (email: EmailSentDataCard["data"][number]) =>
  "message_id" in email ? email.message_id : undefined;

/**
 * tool_name to card, for the web and the phone alike. A renderer returns one
 * card per entry and sets no key: its caller owns sibling identity.
 */
export const CARD_RENDERERS = {
  search_results: (data) => (
    <SearchResultsCard
      search_results={mergeSearchResults<
        SearchResultsData["web"][number],
        SearchResultsData["news"][number]
      >(data)}
    />
  ),
  deep_research_results: (data) => (
    <DeepResearchCard deep_research_results={data} />
  ),
  weather_data: (data) => <WeatherCard weatherData={data} />,
  screenshot_data: (data) => <ScreenshotCard screenshot_data={data} />,

  email_thread_data: (data) => <EmailThreadCard emailThreadData={data} />,
  email_fetch_data: (data) => <EmailListCard emails={toolCardItems(data)} />,
  email_compose_data: (data) => (
    <Box className="mt-3 w-full space-y-3">
      {data.flat().map((email) => (
        <EmailComposeCard emailData={email} key={email.thread_id} />
      ))}
    </Box>
  ),
  email_sent_data: (data) => (
    <Box className="mt-3 w-full space-y-3">
      {data.flat().map((email) => (
        <EmailSentCard emailSentData={email} key={sentEmailKey(email)} />
      ))}
    </Box>
  ),
  contacts_data: (data) => (
    <Box className="mt-3 w-full">
      <ContactListCard contacts={data} />
    </Box>
  ),
  people_search_data: (data) => (
    <Box className="mt-3 w-full">
      <PeopleSearchCard people={data} />
    </Box>
  ),

  calendar_options: (data) => <CalendarOptionsCard calendar_options={data} />,
  calendar_delete_options: (data) => (
    <CalendarDeleteCard calendar_delete_options={data} />
  ),
  calendar_edit_options: (data) => (
    <CalendarEditCard calendar_edit_options={data} />
  ),
  calendar_fetch_data: (data) => <CalendarListCard events={data} />,
  calendar_list_fetch_data: (data) => <CalendarNamesCard calendars={data} />,

  support_ticket_data: (data) => (
    <Box className="mt-3 w-full space-y-3">
      {data.map((ticket) => (
        <SupportTicketCard ticketData={ticket} key={ticket.title} />
      ))}
    </Box>
  ),
  google_docs_data: (data) => <GoogleDocsCard google_docs_data={data} />,
  send_notification_data: (data) => (
    <SentNotificationCard send_notification_data={data} />
  ),
  connect_options: (data) => <ConnectOptionsCard connect_options={data} />,

  twitter_search_data: (data) => (
    <TwitterSearchCard twitter_search_data={data} />
  ),
  twitter_user_data: (data) => (
    <TwitterUserCard twitter_user_data={toolCardItems<TwitterUserData>(data)} />
  ),
  reddit_data: (data) => {
    const { search, post, comments, post_created, comment_created } =
      groupRedditData(data);
    return (
      <Box className="mt-3 w-full space-y-3">
        {search.length > 0 && <RedditSearchCard posts={search} />}
        {post.map((item) => (
          <RedditPostCard key={item.id} post={item} />
        ))}
        {comments.length > 0 && <RedditCommentCard comments={comments} />}
        {post_created.length + comment_created.length > 0 && (
          <RedditCreatedCard posts={post_created} comments={comment_created} />
        )}
      </Box>
    );
  },

  todo_progress: (data, { isStreaming }) => (
    <TodoProgressCard todo_progress={data} isStreaming={isStreaming} />
  ),
  rate_limit_data: (data) => (
    <Fragment>
      {readRateLimits(data).map((item) => (
        <RateLimitCard key={item.feature || "unknown"} data={item} />
      ))}
    </Fragment>
  ),
  todo_data: (data) => <TodoCard card={data} />,
  notification_data: ({ notifications }) => (
    <NotificationListCard
      notifications={notifications}
      title="Your Notifications"
    />
  ),
  briefing_data: (data) => <BriefMessage card={data} />,
  memory_data: (data) => <MemoryCard items={data} />,

  browser_task_data: (data, { timestamp }) => (
    <BrowserTaskCard data={data} emittedAt={timestamp} />
  ),
  code_data: (data) => <CodeExecutionCard code_data={data} />,
  artifact_data: (data) => <FileListCard events={data} />,
  artifact_done: (data) => (
    <ArtifactCard card={ArtifactCardDataSchema.parse(data)} />
  ),
  mcp_app: (data) => <McpApp data={data} />,

  approval_request: (data) => <ApprovalGroupCard items={data} />,
  workflow_draft: (data) => (
    <WorkflowDraftCard draft={draftFromLegacyCard(data)} />
  ),
  workflow_created: (data) => <WorkflowCreatedCard workflow={data} />,

  integration_connection_required: (data) => (
    <Fragment>
      {readIntegrationConnections<IntegrationConnectionData>(data).map(
        (item) => (
          <IntegrationConnectCard
            key={item.integration_id}
            integration_connection_required={item}
          />
        ),
      )}
    </Fragment>
  ),
  integration_list_data: (data) => (
    <IntegrationListCard
      suggestedIntegrations={
        mergeIntegrationList<SuggestedIntegrationCard>(data).suggested
      }
    />
  ),
  device_onboarding_required: (data) => (
    <DeviceOnboardingCard device_onboarding_required={data} />
  ),
  // A resumed stream can replay the same waiting device, so these are read once per code.
  device_approval_required: (data) => (
    <Fragment>
      {readDeviceApprovals<DeviceApproval>(data).map((item) => (
        <DeviceApprovalCard key={item.code} device_approval_required={item} />
      ))}
    </Fragment>
  ),
} satisfies Partial<ToolRenderers>;

/** One card of a turn. A card this build has no drawing for (a feature since retired, or a newer one) shows nothing. */
export function renderToolCard<K extends RenderedToolName>(
  toolName: K,
  data: ToolDataMap[K],
  card: ToolCardMeta = {},
): ReactNode {
  const renderers: Partial<ToolRenderers> = CARD_RENDERERS;
  return renderers[toolName]?.(data, card) ?? null;
}

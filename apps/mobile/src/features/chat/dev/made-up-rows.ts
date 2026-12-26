import type {
  TimelineCard,
  TimelineStep,
  ToolTimeline,
} from "@gaia/shared/api/generated";
import type { ToolCallEntry } from "@gaia/shared/chat";
import type { ApprovalRequestData } from "@gaia/shared/chat/approvals";
import type { ChatListRow } from "../components/chat/chat-rows";

const AT = "2026-12-24T09:30:00Z";
export const NO_TOOLS: ToolTimeline = { steps: [], cards: [], progress: null };

export const asked = (id: string, text: string): ChatListRow => ({
  type: "pending",
  id: `asked-${id}`,
  text,
  files: [],
  tool: null,
  failed: false,
  at: AT,
  withPrev: false,
  withNext: false,
});

type AiRow = Extract<ChatListRow, { type: "ai" }>;

export const answered = (
  id: string,
  bubbles: readonly string[],
  more: Partial<AiRow> = {},
): AiRow => ({
  type: "ai",
  id: `answered-${id}`,
  bubbles,
  timeline: NO_TOOLS,
  followUps: [],
  streaming: false,
  stopped: false,
  failureLine: null,
  canRetry: false,
  imageUrl: null,
  quote: null,
  pinned: false,
  at: AT,
  isWork: false,
  withPrev: false,
  withNext: false,
  ...more,
});

export interface MadeUpStep {
  tool: string;
  category: string;
  message: string;
  app?: string;
}

/** Steps as the server sends them: all answered but, while one runs, the last. */
export function timelineOf(
  steps: readonly MadeUpStep[],
  isLastRunning: boolean,
  asks: readonly ApprovalRequestData[] = [],
): ToolTimeline {
  const calls = steps.map(
    ({ tool, category, message, app }, index): TimelineStep => {
      const isRunning = isLastRunning && index === steps.length - 1;
      const call: ToolCallEntry = {
        tool_name: tool,
        tool_category: category,
        message,
        integration_name: app ?? null,
        icon_url: null,
        show_category: true,
        tool_call_id: `call-${index}`,
        inputs: {},
        output: isRunning ? null : "Done",
      };
      return {
        key: `step-${index}`,
        kind: "tool",
        // The generated JSON type knows no interfaces.
        data: { ...call } as TimelineStep["data"],
      };
    },
  );
  const cards = asks.length
    ? [
        {
          key: "asks",
          card: { tool_name: "approval_request", data: asks, timestamp: AT },
        } as unknown as TimelineCard,
      ]
    : [];
  return { steps: calls, cards, progress: null };
}

export const approval = (
  id: string,
  words: Pick<ApprovalRequestData["description"], "action" | "headline"> & {
    details?: ApprovalRequestData["description"]["details"];
  },
  more: Partial<ApprovalRequestData> = {},
): ApprovalRequestData => ({
  approval_id: id,
  tool_call_id: "",
  gated_tool_name: "GMAIL_SEND_EMAIL",
  integration_name: "Gmail",
  description: { details: [], ...words },
  args_preview: {},
  asked_at: null,
  auto_reason: null,
  outcome: null,
  feedback: null,
  status: "waiting",
  ...more,
});

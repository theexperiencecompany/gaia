import type { ApprovalRequestData } from "@shared/chat";
import type { EmailComposeData } from "@/types/features/mailTypes";

/** Dev fixtures for the action-page prototype. Nothing here comes from the API. */

export type ActionItemKind = "draft" | "approval" | "reconnect";

interface ActionItemBase {
  id: string;
  title: string;
  summary: string;
}

export interface DraftActionItem extends ActionItemBase {
  kind: "draft";
  email: EmailComposeData;
}

export interface ApprovalActionItem extends ActionItemBase {
  kind: "approval";
  approval: ApprovalRequestData;
}

export interface ReconnectActionItem extends ActionItemBase {
  kind: "reconnect";
  integrationId: string;
  integrationName: string;
  detail: string;
}

export type ActionItem =
  | DraftActionItem
  | ApprovalActionItem
  | ReconnectActionItem;

const DRAFT: DraftActionItem = {
  id: "draft-maya",
  kind: "draft",
  title: "Reply to Maya Chen",
  summary: "Moving the design review to Thursday",
  email: {
    to: ["maya@northwind.studio"],
    cc: [],
    bcc: [],
    subject: "Re: Design review timing",
    is_html: true,
    thread_id: "thread-dev-fixture",
    draft_id: null,
    attachments: [],
    body: "<p>Hi Maya,</p><p>Thursday works better for me than Wednesday. I'd rather walk the new onboarding flow with the whole team in the room, and two of us are out until then.</p><p>Does 11:00 your time suit you? I'll move the invite and send the Figma link ahead of time so nobody has to hunt for it.</p><p>Thanks,<br/>Aryan</p>",
  },
};

const APPROVAL: ApprovalActionItem = {
  id: "approval-blacksmith",
  kind: "approval",
  title: "Raise the Blacksmith spend cap",
  summary: "From $250 to $400 a month",
  approval: {
    approval_id: "dev-fixture-approval",
    tool_call_id: "dev-fixture-call",
    gated_tool_name: "blacksmith_update_spend_cap",
    integration_name: "Blacksmith",
    status: "waiting",
    auto_reason: null,
    feedback: null,
    outcome: null,
    asked_at: null,
    args_preview: { monthly_cap_usd: 400, previous_cap_usd: 250 },
    description: {
      action: "Raise the spend cap",
      headline: "Raise the Blacksmith monthly spend cap to $400",
      confirm: "Raise cap",
      details: [
        { label: "Current cap", value: "$250 a month" },
        { label: "New cap", value: "$400 a month" },
        {
          label: "Why now",
          value: "CI is at 92% of the cap with 9 days left in the cycle",
        },
      ],
    },
  },
};

const RECONNECT: ReconnectActionItem = {
  id: "reconnect-posthog",
  kind: "reconnect",
  title: "Reconnect PostHog",
  summary: "Sign-in expired two days ago",
  integrationId: "posthog",
  integrationName: "PostHog",
  detail:
    "The sign-in expired, so GAIA could not read yesterday's numbers for your morning brief. Reconnect to bring them back.",
};

export const MORNING_ITEMS: readonly ActionItem[] = [
  DRAFT,
  APPROVAL,
  RECONNECT,
];

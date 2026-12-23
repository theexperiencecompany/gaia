import { z } from "zod";
import type {
  ApprovalRequestEntryData,
  DraftedWorkflow,
  NotificationChannel,
  TriggerConfig,
  WorkflowDraftData,
} from "../api/generated";
import { isNotificationChannel } from "../constants/channels";
import { WORKFLOW_DELIVERIES } from "../workflows/delivery";

/** The API's gated tool that creates a drafted workflow; its approval renders as the draft card. */
export const CREATE_DRAFTED_WORKFLOW_TOOL = "create_drafted_workflow";

/** The approval a drafted workflow's editor decides, as the chat screen shows it now. */
export type DraftApproval = Pick<
  ApprovalRequestEntryData,
  "approval_id" | "status" | "action"
>;

export const notificationChannelSchema = z.custom<NotificationChannel>(
  (value) => typeof value === "string" && isNotificationChannel(value),
);

const DraftedTriggerSchema = z
  .object({
    type: z.string(),
    enabled: z.boolean().optional(),
    cron_expression: z.string().nullish(),
    timezone: z.string().nullish(),
    trigger_name: z.string().nullish(),
    trigger_data: z
      .object({ trigger_name: z.string() })
      .catchall(z.unknown())
      .nullish(),
  })
  .catchall(z.unknown())
  // The one boundary between a draft and the wire: the API validates it.
  .transform((draft) => draft as TriggerConfig);

/** A create_drafted_workflow approval's args, as the gate recorded them. */
export const DraftedWorkflowSchema = z.object({
  title: z.string().min(1),
  description: z.string().nullish(),
  prompt: z.string().min(1),
  icon: z.string().nullish(),
  icon_color: z.string().nullish(),
  trigger_config: DraftedTriggerSchema,
  runs_only_when: z.string().nullish(),
  delivery: z.enum(WORKFLOW_DELIVERIES),
  delivery_channel: notificationChannelSchema.nullish(),
  integration_ids: z.array(z.string()).nullish(),
}) satisfies z.ZodType<DraftedWorkflow>;

/** A workflow_draft card from an old chat, read as the draft it described. */
export function draftFromLegacyCard(card: WorkflowDraftData): DraftedWorkflow {
  return {
    title: card.suggested_title,
    description: card.suggested_description,
    prompt: card.prompt,
    trigger_config: {
      type: card.trigger_type,
      cron_expression: card.cron_expression,
      trigger_name: card.trigger_slug,
    } as TriggerConfig,
    runs_only_when: card.runs_only_when,
    delivery: card.delivery,
    integration_ids: card.integration_ids,
  };
}

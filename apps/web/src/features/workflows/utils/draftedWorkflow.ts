import { WORKFLOW_DELIVERIES } from "@gaia/shared";
import type { DraftedWorkflow, WorkflowDraftData } from "@shared/api/generated";
import { z } from "zod";
import {
  chosenDelivery,
  chosenDeliveryChannel,
  notificationChannelSchema,
  type WorkflowFormData,
} from "../schemas/workflowFormSchema";
import { isIntegrationTrigger, toTriggerConfig } from "../triggers/types";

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
  .transform(toTriggerConfig);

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
    trigger_config: toTriggerConfig({
      type: card.trigger_type,
      cron_expression: card.cron_expression,
      trigger_name: card.trigger_slug,
    }),
    runs_only_when: card.runs_only_when,
    delivery: card.delivery,
    integration_ids: card.integration_ids,
  };
}

/** The workflow a submitted form describes, as the API creates it. */
export function draftedFromForm(
  data: WorkflowFormData,
  integrationIds: string[],
): DraftedWorkflow {
  return {
    title: data.title,
    description: data.description || undefined,
    prompt: data.prompt,
    icon: data.icon ?? undefined,
    icon_color: data.icon_color ?? undefined,
    trigger_config: toTriggerConfig(data.trigger_config),
    // The server refuses a condition on a trigger with no event to read.
    runs_only_when:
      isIntegrationTrigger(data.trigger_config) && data.gate.enabled
        ? data.gate.condition.trim() || undefined
        : undefined,
    delivery: chosenDelivery(data),
    delivery_channel: chosenDeliveryChannel(data),
    integration_ids: integrationIds.length > 0 ? integrationIds : undefined,
  };
}

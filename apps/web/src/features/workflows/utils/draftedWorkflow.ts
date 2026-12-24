import type { DraftedWorkflow } from "@shared/api/generated";
import {
  chosenDelivery,
  chosenDeliveryChannel,
  type WorkflowFormData,
} from "../schemas/workflowFormSchema";
import { isIntegrationTrigger, toTriggerConfig } from "../triggers/types";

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

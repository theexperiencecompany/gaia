import type { DraftedWorkflow } from "@shared/api/generated";
import type { WorkflowFormData } from "@/features/workflows/schemas/workflowFormSchema";
import { createDefaultTriggerConfig } from "@/features/workflows/triggers/registry";
import { findTriggerSchema } from "@/features/workflows/triggers/utils";
import { getUserHomeTimezone } from "@/lib/timezone";

/** The form values a create-mode modal starts from when the agent drafted the workflow. */
export function buildDraftFormValues(
  draft: DraftedWorkflow,
  triggerSchemas: Parameters<typeof findTriggerSchema>[0],
): WorkflowFormData {
  const trigger = draft.trigger_config;

  let activeTab: WorkflowFormData["activeTab"] = "manual";
  if (trigger.type === "schedule") activeTab = "schedule";
  else if (trigger.type === "integration") activeTab = "trigger";

  let triggerConfig: WorkflowFormData["trigger_config"];
  let selectedTriggerValue = "";

  if (trigger.type === "schedule") {
    triggerConfig = {
      type: "schedule" as const,
      enabled: true,
      cron_expression: trigger.cron_expression || "0 9 * * *",
      timezone: trigger.timezone || getUserHomeTimezone(),
    };
  } else if (trigger.type === "integration" && trigger.trigger_name) {
    // Normalize trigger_name: backend may return composio_slug, frontend needs slug
    const schema = findTriggerSchema(triggerSchemas, trigger.trigger_name);
    const normalizedSlug = schema?.slug ?? trigger.trigger_name;

    const defaultConfig = createDefaultTriggerConfig(normalizedSlug);
    if (defaultConfig) {
      // The agent may have filled the trigger's settings; they win over the defaults.
      triggerConfig = {
        ...defaultConfig,
        trigger_slug: normalizedSlug,
        trigger_data: {
          ...defaultConfig.trigger_data,
          ...trigger.trigger_data,
          trigger_name: normalizedSlug,
        },
      };
    } else {
      triggerConfig = {
        type: normalizedSlug,
        enabled: true,
        trigger_name: normalizedSlug,
      };
    }
    selectedTriggerValue = normalizedSlug;
  } else {
    triggerConfig = {
      type: "manual" as const,
      enabled: true,
    };
  }

  return {
    title: draft.title,
    description: draft.description || undefined,
    prompt: draft.prompt,
    icon: draft.icon ?? null,
    icon_color: draft.icon_color ?? null,
    activeTab,
    selectedTrigger: selectedTriggerValue,
    trigger_config: triggerConfig,
    // The agent chose it from what the user asked for.
    delivery: draft.delivery,
    delivery_channel: draft.delivery_channel ?? null,
    gate: { condition: draft.runs_only_when ?? "", enabled: true },
  };
}

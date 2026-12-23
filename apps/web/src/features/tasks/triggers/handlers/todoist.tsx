/**
 * Todoist Trigger Handler
 *
 * Handles UI configuration for Todoist triggers.
 * Simple trigger with no additional configuration needed.
 */

import type { RegisteredHandler } from "@/features/tasks/triggers/registry";
import type { TriggerConfigDraft } from "@/features/tasks/triggers/types";

// =============================================================================
// HANDLER DEFINITION
// =============================================================================

export const todoistTriggerHandler: RegisteredHandler = {
  triggerSlugs: ["todoist_new_task_created"],

  createDefaultConfig: (slug: string): TriggerConfigDraft => ({
    type: "integration",
    enabled: true,
    trigger_name: slug,
    trigger_data: {
      trigger_name: slug,
    },
  }),

  // No custom settings component needed - simple trigger
  SettingsComponent: undefined,

  getDisplayInfo: () => ({
    label: "on new task",
    integrationId: "todoist",
  }),
};

/**
 * Linear Trigger Handler
 *
 * Handles UI configuration for Linear triggers.
 */

import type { LinearConfig } from "@/features/tasks/triggers/handlers/LinearSettings";
import { LinearSettings } from "@/features/tasks/triggers/handlers/LinearSettings";
import type { RegisteredHandler } from "@/features/tasks/triggers/registry";
import type { TriggerConfigDraft } from "@/features/tasks/triggers/types";

// =============================================================================
// HANDLER DEFINITION
// =============================================================================

export const linearTriggerHandler: RegisteredHandler = {
  triggerSlugs: [
    "linear_issue_created",
    "linear_issue_updated",
    "linear_comment_added",
  ],

  createDefaultConfig: (slug: string): TriggerConfigDraft => ({
    type: "integration",
    enabled: true,
    trigger_name: slug,
    trigger_data: {
      trigger_name: slug,
      team_id: "",
    },
  }),

  SettingsComponent: LinearSettings,

  getDisplayInfo: (config) => {
    const triggerName = (config as LinearConfig).trigger_name || config.type;
    let label = "on linear event";
    if (triggerName === "linear_issue_created") label = "on new issue";
    if (triggerName === "linear_issue_updated") label = "on issue updated";
    if (triggerName === "linear_comment_added") label = "on new comment";

    return {
      label,
      integrationId: "linear",
    };
  },
};

/**
 * Gmail Trigger Handler
 *
 * Handles UI configuration for Gmail/email triggers.
 * gmail_poll_inbox supports configurable polling interval.
 */

import { GmailTriggerSettings } from "@/features/tasks/triggers/handlers/GmailTriggerSettings";
import type { RegisteredHandler } from "@/features/tasks/triggers/registry";
import type { TriggerConfigDraft } from "@/features/tasks/triggers/types";

// =============================================================================
// HANDLER DEFINITION
// =============================================================================

export const gmailTriggerHandler: RegisteredHandler = {
  triggerSlugs: [
    "gmail_new_message",
    "email",
    "gmail_poll_inbox",
    "gmail_email_sent",
  ],

  createDefaultConfig: (slug: string): TriggerConfigDraft => {
    if (slug === "gmail_poll_inbox") {
      return {
        type: "integration",
        enabled: true,
        trigger_name: slug,
        trigger_data: {
          trigger_name: slug,
          interval: 15,
        },
      };
    }
    return {
      type: "integration",
      enabled: true,
      trigger_name: slug,
      trigger_data: {
        trigger_name: slug,
      },
    };
  },

  SettingsComponent: GmailTriggerSettings,

  getDisplayInfo: (config) => ({
    label:
      config.trigger_name === "gmail_email_sent"
        ? "on sent emails"
        : "on new emails",
    integrationId: "gmail",
  }),
};

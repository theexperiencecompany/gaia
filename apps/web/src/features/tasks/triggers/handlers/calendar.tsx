/**
 * Google Calendar Trigger Handler
 *
 * Handles UI configuration for calendar triggers:
 * - calendar_event_created
 * - calendar_event_starting_soon
 */

import type {
  CalendarConfig,
  CalendarTriggerData,
} from "@/features/tasks/triggers/handlers/CalendarSettings";
import { CalendarSettings } from "@/features/tasks/triggers/handlers/CalendarSettings";
import type { RegisteredHandler } from "@/features/tasks/triggers/registry";
import type { TriggerConfigDraft } from "@/features/tasks/triggers/types";

// =============================================================================
// HANDLER DEFINITION
// =============================================================================

export const calendarTriggerHandler: RegisteredHandler = {
  triggerSlugs: ["calendar_event_created", "calendar_event_starting_soon"],

  createDefaultConfig: (slug: string): TriggerConfigDraft => {
    const baseTriggerData: CalendarTriggerData = {
      trigger_name: slug,
      calendar_ids: ["primary"],
    };

    if (slug === "calendar_event_starting_soon") {
      baseTriggerData.minutes_before_start = 10;
      baseTriggerData.include_all_day = false;
    }

    return {
      type: "integration",
      enabled: true,
      trigger_name: slug,
      trigger_data: baseTriggerData,
    };
  },

  SettingsComponent: CalendarSettings,

  getDisplayInfo: (config) => {
    const triggerName = (config as CalendarConfig).trigger_name;
    return {
      label:
        triggerName === "calendar_event_starting_soon"
          ? "event starting soon"
          : "on new calendar event",
      integrationId: "googlecalendar",
    };
  },
};

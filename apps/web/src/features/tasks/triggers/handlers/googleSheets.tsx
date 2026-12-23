/**
 * Google Sheets Trigger Handler
 *
 * Handles UI configuration for Google Sheets triggers.
 */

import type { GoogleSheetsConfig } from "@/features/tasks/triggers/handlers/GoogleSheetsSettings";
import { GoogleSheetsSettings } from "@/features/tasks/triggers/handlers/GoogleSheetsSettings";
import type { RegisteredHandler } from "@/features/tasks/triggers/registry";
import type { TriggerConfigDraft } from "@/features/tasks/triggers/types";

// =============================================================================
// HANDLER REGISTRATION
// =============================================================================

export const googleSheetsTriggerHandler: RegisteredHandler = {
  triggerSlugs: ["google_sheets_new_row", "google_sheets_new_sheet"],

  createDefaultConfig: (slug: string): TriggerConfigDraft => ({
    type: "integration",
    enabled: true,
    trigger_name: slug,
    trigger_data: {
      trigger_name: slug,
      spreadsheet_ids: [],
      sheet_names: [],
    },
  }),

  SettingsComponent: GoogleSheetsSettings,

  getDisplayInfo: (config) => {
    const triggerName =
      (config as GoogleSheetsConfig).trigger_name || config.type;
    return {
      label:
        triggerName === "google_sheets_new_row" ? "on new row" : "on new sheet",
      integrationId: "googlesheets",
    };
  },
};

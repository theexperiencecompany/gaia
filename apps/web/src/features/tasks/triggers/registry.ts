/**
 * Trigger Handler Registry
 *
 * Maps trigger slugs to their UI handlers.
 * Provides lookup functions for finding handlers by slug.
 *
 * SCALABILITY:
 * - Handlers are registered once at import time
 * - O(1) lookup by slug
 * - New handlers can be added by creating a handler file and registering here
 */

import type { ComponentType } from "react";
import { asanaTriggerHandler } from "@/features/tasks/triggers/handlers/asana";
import { calendarTriggerHandler } from "@/features/tasks/triggers/handlers/calendar";
import { githubTriggerHandler } from "@/features/tasks/triggers/handlers/github";
import { gmailTriggerHandler } from "@/features/tasks/triggers/handlers/gmail";
import { googleDocsTriggerHandler } from "@/features/tasks/triggers/handlers/googleDocs";
import { googleSheetsTriggerHandler } from "@/features/tasks/triggers/handlers/googleSheets";
import { linearTriggerHandler } from "@/features/tasks/triggers/handlers/linear";
import { notionTriggerHandler } from "@/features/tasks/triggers/handlers/notion";
import { slackTriggerHandler } from "@/features/tasks/triggers/handlers/slack";
import { todoistTriggerHandler } from "@/features/tasks/triggers/handlers/todoist";
import type {
  TriggerConfigDraft,
  TriggerSchema,
} from "@/features/tasks/triggers/types";

// =============================================================================
// HANDLER INTERFACE (simplified for scalability)
// =============================================================================

/**
 * Display info returned by handlers.
 */
export interface TriggerDisplayInfo {
  label: string;
  integrationId: string | null;
}

/**
 * Props for trigger settings components.
 * Uses generic TriggerConfigDraft to avoid type-specific coupling.
 */
export interface TriggerSettingsProps {
  triggerConfig: TriggerConfigDraft;
  onConfigChange: (config: TriggerConfigDraft) => void;
}

/**
 * Simplified handler interface for the registry.
 * Uses TriggerConfigDraft directly to avoid complex generics.
 */
export interface RegisteredHandler {
  /** Trigger slugs this handler supports */
  triggerSlugs: string[];

  /** Create default trigger config for this type */
  createDefaultConfig: (
    slug: string,
    schema?: TriggerSchema,
  ) => TriggerConfigDraft;

  /** Optional: Custom settings component for advanced configuration */
  SettingsComponent?: ComponentType<TriggerSettingsProps>;

  /** Get display info (label, integrationId) for this trigger */
  getDisplayInfo: (
    config: TriggerConfigDraft,
    schema?: TriggerSchema,
  ) => TriggerDisplayInfo;
}

// =============================================================================
// REGISTRY
// =============================================================================

/**
 * All registered trigger handlers.
 * To add a new trigger:
 * 1. Create handler file in handlers/
 * 2. Add to this array
 */
const handlers: RegisteredHandler[] = [
  asanaTriggerHandler,
  calendarTriggerHandler,
  githubTriggerHandler,
  gmailTriggerHandler,
  googleDocsTriggerHandler,
  googleSheetsTriggerHandler,
  linearTriggerHandler,
  notionTriggerHandler,
  slackTriggerHandler,
  todoistTriggerHandler,
];

/**
 * Map of slug -> handler for efficient lookup.
 */
const slugToHandler = new Map<string, RegisteredHandler>();

// Build the lookup map
for (const handler of handlers) {
  for (const slug of handler.triggerSlugs) {
    slugToHandler.set(slug, handler);
  }
}

// =============================================================================
// LOOKUP FUNCTIONS
// =============================================================================

/**
 * Get a trigger handler by its slug.
 *
 * @param slug - The trigger slug (e.g., "gmail_new_message", "calendar_event_created")
 * @returns The handler or undefined if not found
 */
export function getTriggerHandler(slug: string): RegisteredHandler | undefined {
  return slugToHandler.get(slug);
}

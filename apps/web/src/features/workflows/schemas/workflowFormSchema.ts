/**
 * Workflow Form Schema
 *
 * Zod validation for workflow creation/edit form.
 *
 * SCALABILITY NOTE:
 * - Trigger configs use a flexible schema that validates base fields only
 * - Backend is the source of truth for trigger-specific validation
 * - New triggers can be added without changing this schema
 */

import { WORKFLOW_DELIVERIES } from "@gaia/shared";
import type { WorkflowDelivery } from "@shared/api/generated";
import { z } from "zod";
import {
  isNotificationChannel,
  type NotificationChannel,
} from "@/features/notification/constants";
import { isValidTimezone } from "@/lib/timezone";
import type {
  TriggerConfigDraft,
  Workflow,
} from "@/types/features/workflowTypes";
import { workflowApi } from "../api/workflowApi";
import { GATE_CONDITION_MAX_CHARS } from "../constants/gates";

export const notificationChannelSchema = z.custom<NotificationChannel>(
  (value) => typeof value === "string" && isNotificationChannel(value),
);

// =============================================================================
// TRIGGER CONFIG SCHEMAS
// =============================================================================

// Built-in triggers (schedule, manual) have strict schemas since they're frontend-controlled
const scheduleTriggerConfigSchema = z.object({
  type: z.literal("schedule"),
  enabled: z.boolean(),
  cron_expression: z
    .string()
    .trim()
    .min(1, "Cron expression is required")
    .superRefine(async (value, ctx) => {
      // The server owns the recurring-schedule rule; asked once per submit.
      const verdict = await workflowApi.validateCron(value);
      if (!verdict.valid) {
        ctx.addIssue({
          code: "custom",
          message: verdict.error ?? "Invalid schedule",
        });
      }
    }),
  timezone: z
    .string()
    .min(1)
    .refine((value) => isValidTimezone(value), { message: "Invalid timezone" }),
  next_run: z.string().optional(),
});

const manualTriggerConfigSchema = z.object({
  type: z.literal("manual"),
  enabled: z.boolean(),
});

// Integration triggers (gmail, calendar, slack, ...): base fields only, the backend validates the rest.
// A built-in type is judged by its own schema only, so a refused schedule cannot pass as an integration.
const integrationTriggerConfigSchema = z
  .object({
    type: z.string().refine((type) => type !== "schedule" && type !== "manual"),
    enabled: z.boolean(),
  })
  .catchall(z.unknown()); // Allow any additional properties

// Combined trigger config - tries built-in first, then falls back to generic
// The form edits a TriggerConfigDraft; the API validates the wire config.
const triggerConfigSchema: z.ZodType<TriggerConfigDraft, TriggerConfigDraft> =
  z.union([
    scheduleTriggerConfigSchema,
    manualTriggerConfigSchema,
    integrationTriggerConfigSchema,
  ]);

// =============================================================================
// MAIN FORM SCHEMA
// =============================================================================

export const workflowFormSchema = z.object({
  title: z.string().min(1, "Title is required").max(100, "Title too long"),
  description: z
    .string()
    .max(300, "Description too long (max 300 characters)")
    .transform((val) => val.trim() || undefined)
    .optional(),
  prompt: z.string().min(1, "Prompt is required").max(5000, "Prompt too long"),
  icon: z.string().max(64).nullable(),
  icon_color: z
    .string()
    .regex(/^#[0-9a-fA-F]{6}$/, "Invalid color")
    .nullable(),
  activeTab: z.enum(["manual", "schedule", "trigger"]),
  selectedTrigger: z.string(),
  trigger_config: triggerConfigSchema,
  // null until chosen: a new workflow has no default delivery, and this refusal
  // keeps it from being created without one.
  delivery: z
    .enum(WORKFLOW_DELIVERIES)
    .nullable()
    .superRefine((delivery, ctx) => {
      if (delivery === null) {
        ctx.addIssue({
          code: "custom",
          message: "Choose how you hear about each run",
        });
      }
    }),
  // The chat app a "now" result goes to; null sends it where the user's default points.
  delivery_channel: notificationChannelSchema.nullable(),
  // "Runs only when": an empty condition is no gate. A system gate's is its preset's wording.
  gate: z.object({
    condition: z
      .string()
      .max(
        GATE_CONDITION_MAX_CHARS,
        `Condition too long (max ${GATE_CONDITION_MAX_CHARS} characters)`,
      ),
    enabled: z.boolean(),
  }),
});

// Export the inferred type
export type WorkflowFormData = z.infer<typeof workflowFormSchema>;

// =============================================================================
// HELPER FUNCTIONS
// =============================================================================

export const NO_GATE: WorkflowFormData["gate"] = {
  condition: "",
  enabled: true,
};

/**
 * Get default form values for new workflow creation.
 */
export const getDefaultFormValues = (): WorkflowFormData => ({
  title: "",
  description: undefined,
  prompt: "",
  icon: null,
  icon_color: null,
  activeTab: "manual",
  selectedTrigger: "",
  trigger_config: {
    type: "manual",
    enabled: true,
  },
  delivery: null,
  delivery_channel: null,
  gate: NO_GATE,
});

/**
 * The delivery a submitted form carries. The schema refuses null, so a form
 * that reached submit always has one; reaching here without it is a bug.
 */
export const chosenDelivery = (data: WorkflowFormData): WorkflowDelivery => {
  if (data.delivery === null) {
    throw new Error("A workflow cannot be saved without a delivery mode");
  }
  return data.delivery;
};

/**
 * The chat app a submitted form sends results to. Only a "now" result is sent
 * anywhere, so any other delivery carries none.
 */
export const chosenDeliveryChannel = (
  data: WorkflowFormData,
): WorkflowFormData["delivery_channel"] =>
  data.delivery === "now" ? data.delivery_channel : null;

/**
 * Convert existing workflow to form data for editing.
 * Works generically for any trigger type.
 */
export const workflowToFormData = (workflow: Workflow): WorkflowFormData => {
  const triggerType = workflow.trigger_config.type;

  // For integration triggers, the specific trigger slug may live at
  // `trigger_name` (new format), `trigger_data.trigger_name` (structured), or
  // in `type` itself (old format) — check all three for backward compat.
  const triggerName = (workflow.trigger_config as { trigger_name?: string })
    .trigger_name;
  const triggerDataName = (
    workflow.trigger_config as { trigger_data?: { trigger_name?: string } }
  ).trigger_data?.trigger_name;

  // Determine which tab should be active
  // Built-in triggers: schedule, manual -> their respective tabs
  // Everything else (gmail, calendar, slack, etc.) -> trigger tab
  const isBuiltInTrigger =
    triggerType === "schedule" || triggerType === "manual";
  const activeTab = isBuiltInTrigger
    ? (triggerType as "schedule" | "manual")
    : "trigger";

  // For integration triggers, selectedTrigger is the specific trigger slug.
  // Priority: trigger_name > trigger_data.trigger_name > type (for old format)
  // Note: For category-based types (calendar, email, app), we need the slug, not the category
  const isCategory = ["calendar", "email", "app"].includes(triggerType);
  const selectedTrigger = isBuiltInTrigger
    ? ""
    : triggerName || triggerDataName || (isCategory ? "" : triggerType);

  return {
    title: workflow.title,
    description: workflow.description || undefined,
    prompt: workflow.prompt || workflow.description || workflow.title,
    icon: workflow.icon ?? null,
    icon_color: workflow.icon_color ?? null,
    activeTab,
    selectedTrigger,
    trigger_config: workflow.trigger_config,
    delivery: workflow.delivery,
    delivery_channel: workflow.delivery_channel ?? null,
    gate: workflow.gate
      ? {
          condition: workflow.gate.display_condition,
          enabled: workflow.gate.enabled,
        }
      : NO_GATE,
  };
};

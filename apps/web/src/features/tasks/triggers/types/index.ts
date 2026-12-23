export type { TriggerSchema } from "@/features/tasks/triggers/types/base";

/**
 * An event being set up. trigger_data is its own fields, which differ per event;
 * the server is the one that checks them.
 */
export type TriggerConfigDraft = {
  type: "integration";
  enabled: boolean;
  trigger_name?: string;
  trigger_data?: ({ trigger_name: string } & Record<string, unknown>) | null;
} & Record<string, unknown>;

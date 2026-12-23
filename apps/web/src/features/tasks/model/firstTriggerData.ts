import type { TriggerData } from "@/features/tasks/model/taskModel.types";
import { getTriggerHandler } from "@/features/tasks/triggers/registry";

/** A fresh event's own settings, as its app's handler starts them. */
export function firstTriggerData(trigger: string): TriggerData {
  const data =
    getTriggerHandler(trigger)?.createDefaultConfig(trigger).trigger_data;
  const { trigger_name: _name, ...settings } = data ?? { trigger_name: "" };
  return settings;
}

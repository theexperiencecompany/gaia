"use client";

import type { TriggerData } from "@/features/tasks/model/taskModel.types";
import { getTriggerHandler } from "@/features/tasks/triggers/registry";

/** A fresh event's own settings, as its app's handler starts them. */
export function firstTriggerData(trigger: string): TriggerData {
  const data =
    getTriggerHandler(trigger)?.createDefaultConfig(trigger).trigger_data;
  const { trigger_name: _name, ...settings } = data ?? { trigger_name: "" };
  return settings;
}

/** The chosen event's own settings, from its app's handler; an event that takes none shows nothing. */
export default function EventSettings({
  trigger,
  data,
  onChange,
}: {
  trigger: string;
  data: TriggerData;
  onChange: (data: TriggerData) => void;
}) {
  const Settings = getTriggerHandler(trigger)?.SettingsComponent;
  if (!Settings) return null;
  return (
    <Settings
      triggerConfig={{
        type: "integration",
        enabled: true,
        trigger_name: trigger,
        trigger_data: { ...data, trigger_name: trigger },
      }}
      onConfigChange={(config) => {
        const { trigger_name: _name, ...settings } = config.trigger_data ?? {
          trigger_name: trigger,
        };
        onChange(settings);
      }}
    />
  );
}

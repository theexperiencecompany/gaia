import { formatHour } from "@gaia/shared/utils";
import { useState } from "react";
import { Text } from "@/components/card-kit/elements";
import { useQuietHours } from "../hooks/useQuietHours";
import { HourSheet } from "./HourSheet";
import { SettingsGroup } from "./SettingsGroup";
import { SettingsRow } from "./SettingsRow";
import { SettingsError, SettingsSkeleton } from "./SettingsStates";
import { SettingsSwitchRow } from "./SettingsSwitchRow";

const HOUR_FIELDS = [
  { field: "start_hour", label: "From" },
  { field: "end_hour", label: "Until" },
] as const;

export function QuietHoursGroup() {
  const { hours, isError, refetch, save } = useQuietHours();
  const [editing, setEditing] = useState<"start_hour" | "end_hour" | null>(
    null,
  );
  if (isError && !hours)
    return <SettingsError onRetry={() => void refetch()} />;
  if (!hours) return <SettingsSkeleton rows={1} />;

  return (
    <SettingsGroup footer="During quiet hours this phone stays silent and chat apps wait until they end. Reminders and anything urgent still come through.">
      <SettingsSwitchRow
        label="Quiet hours"
        testID="toggle-quiet-hours"
        value={hours.enabled}
        onChange={(enabled) => save({ ...hours, enabled })}
      />
      {hours.enabled
        ? HOUR_FIELDS.map(({ field, label }) => (
            <SettingsRow
              key={field}
              label={label}
              trailing={
                <Text className="text-ink-muted">
                  {formatHour(hours[field])}
                </Text>
              }
              onPress={() => setEditing(field)}
            />
          ))
        : null}
      {HOUR_FIELDS.map(({ field, label }) => (
        <HourSheet
          key={field}
          title={label}
          isOpen={editing === field}
          selected={hours[field]}
          excluded={field === "start_hour" ? hours.end_hour : hours.start_hour}
          onSelect={(hour) => save({ ...hours, [field]: hour })}
          onClose={() => setEditing(null)}
        />
      ))}
    </SettingsGroup>
  );
}

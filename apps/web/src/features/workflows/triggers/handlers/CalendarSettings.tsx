/**
 * Google Calendar Trigger Settings
 *
 * UI configuration for calendar triggers:
 * - calendar_event_created
 * - calendar_event_starting_soon
 */

"use client";

import { ListBox, Select, Spinner } from "@heroui/react";
import type {
  CalendarEventCreatedConfig,
  CalendarEventStartingSoonConfig,
} from "@shared/api/generated";
import { useMemo } from "react";
import { fieldVariants } from "@/components/shared/fieldVariants";
import { GaiaListBoxItem } from "@/components/shared/GaiaListBoxItem";
import { GaiaSelectValue } from "@/components/shared/GaiaSelectValue";
import { useCalendarsQuery } from "@/features/calendar/hooks/useCalendarsQuery";
import { IntervalPicker } from "../components/IntervalPicker";
import {
  TriggerSettingRow,
  TriggerSettingsCard,
} from "../components/TriggerSettingsCard";
import { TriggerToggleRow } from "../components/TriggerToggleRow";
import type { TriggerSettingsProps } from "../registry";
import type { TriggerConfigDraft } from "../types";

// The draft holds whichever slug the picker set, so trigger_name is any string.
export type CalendarTriggerData = Omit<
  CalendarEventCreatedConfig,
  "trigger_name"
> &
  Omit<CalendarEventStartingSoonConfig, "trigger_name"> & {
    trigger_name: string;
  };

export interface CalendarConfig extends TriggerConfigDraft {
  trigger_name?: string;
  trigger_data?: CalendarTriggerData;
}

export function CalendarSettings({
  triggerConfig,
  onConfigChange,
}: Readonly<TriggerSettingsProps>) {
  const { data: calendars = [], isLoading: calendarsLoading } =
    useCalendarsQuery();

  const config = triggerConfig as CalendarConfig;
  const triggerData = config.trigger_data;

  // Helper to update trigger_data only
  const updateTriggerData = (updates: Partial<CalendarTriggerData>) => {
    const currentTriggerData = triggerData || {
      trigger_name: config.trigger_name || "",
      calendar_ids: ["primary"],
    };
    onConfigChange({
      ...triggerConfig,
      trigger_data: {
        ...currentTriggerData,
        ...updates,
      },
    });
  };

  // Derive the visible selection from trigger_data + loaded calendars instead
  // of mirroring props into state: mutations already persist through
  // updateTriggerData, so this stays in sync without an adjustment effect.
  const selectedCalendars = useMemo(() => {
    // Until calendars load (or without saved ids) show the default "primary".
    if (calendars.length === 0) return new Set(["primary"]);
    const calIds = triggerData?.calendar_ids;
    if (!calIds || !Array.isArray(calIds)) return new Set(["primary"]);

    const mappedIds = new Set<string>();
    for (const id of calIds) {
      if (id === "primary") {
        const primaryCal = calendars.find((c) => c.primary);
        if (primaryCal) mappedIds.add(primaryCal.id);
      } else {
        mappedIds.add(id);
      }
    }

    // Check if all calendars are selected
    const allIds = calendars.map((c) => c.id);
    if (allIds.length > 0 && allIds.every((id) => mappedIds.has(id))) {
      mappedIds.add("all");
    }

    return mappedIds;
  }, [calendars, triggerData?.calendar_ids]);

  const handleCalendarChange = (keys: Set<string>) => {
    const calendarIds = Array.from(keys).filter((k) => k !== "all");
    updateTriggerData({
      calendar_ids: calendarIds.length > 0 ? calendarIds : ["primary"],
    });
  };

  const handleSelectionChange = (keys: Set<string>) => {
    const newKeys = new Set(keys);

    if (newKeys.has("all") && !selectedCalendars.has("all")) {
      const allIds = calendars.map((c) => c.id);
      handleCalendarChange(new Set(["all", ...allIds]));
    } else if (!newKeys.has("all") && selectedCalendars.has("all")) {
      handleCalendarChange(new Set([]));
    } else if (newKeys.has("all") && newKeys.size < calendars.length + 1) {
      newKeys.delete("all");
      handleCalendarChange(newKeys);
    } else {
      const allIds = calendars.map((c) => c.id);
      const hasAllItems = allIds.every((id) => newKeys.has(id));
      if (hasAllItems) {
        newKeys.add("all");
      }
      handleCalendarChange(newKeys);
    }
  };

  const handleMinutesChange = (value: number) => {
    updateTriggerData({ minutes_before_start: value });
  };

  const handleAllDayChange = (checked: boolean) => {
    updateTriggerData({ include_all_day: checked });
  };

  const calendarItems = [
    { id: "all", name: "Select All" },
    ...calendars.map((cal) => ({
      id: cal.id,
      name: `${cal.summary ?? ""} ${cal.primary ? "(Primary)" : ""}`,
    })),
  ];

  const isEventStartingSoon =
    config.trigger_name === "calendar_event_starting_soon";

  return (
    <TriggerSettingsCard>
      <TriggerSettingRow
        label="Calendars"
        hint="Leave empty to watch all calendars"
      >
        <Select
          aria-label="Select calendars"
          placeholder="Select calendars to monitor"
          selectionMode="multiple"
          className={fieldVariants({
            labelPlacement: "inside",
            className: "w-full",
          })}
          value={Array.from(selectedCalendars)}
          onChange={(keys) => handleSelectionChange(new Set(keys as string[]))}
        >
          <Select.Trigger>
            {calendarsLoading ? <Spinner size="sm" /> : <GaiaSelectValue />}
            <Select.Indicator />
          </Select.Trigger>
          <Select.Popover>
            <ListBox>
              {calendarItems.map((item) => (
                <GaiaListBoxItem
                  key={item.id}
                  id={item.id}
                  textValue={item.name}
                />
              ))}
            </ListBox>
          </Select.Popover>
        </Select>
      </TriggerSettingRow>

      {isEventStartingSoon && (
        <>
          <TriggerSettingRow label="Remind me before">
            <IntervalPicker
              value={triggerData?.minutes_before_start ?? 10}
              onChange={handleMinutesChange}
            />
          </TriggerSettingRow>
          <TriggerToggleRow
            label="Include all-day events"
            hint="Trigger for events without a set time"
            isSelected={triggerData?.include_all_day ?? false}
            onValueChange={handleAllDayChange}
          />
        </>
      )}
    </TriggerSettingsCard>
  );
}

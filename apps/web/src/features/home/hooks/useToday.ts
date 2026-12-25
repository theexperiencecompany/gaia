"use client";

import { integrationConnectionState } from "@shared/utils";
import { useMemo } from "react";

import { useCalendarsQuery } from "@/features/calendar/hooks/useCalendarsQuery";
import { useUpcomingEventsQuery } from "@/features/calendar/hooks/useUpcomingEventsQuery";
import { useNow } from "@/features/home/hooks/useNow";
import { eventsOf } from "@/features/home/model/day";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";

/** As many events as a day's column could ever hold. */
const EVENTS_READ = 50;

/** Today's meetings and the minute it is; no meetings while there is no calendar to read. */
export function useToday() {
  const now = useNow();
  const { getIntegrationStatus } = useIntegrations();
  const hasCalendar =
    integrationConnectionState(
      getIntegrationStatus("googlecalendar")?.status,
    ) === "connected";
  const { data } = useUpcomingEventsQuery(EVENTS_READ, {
    enabled: hasCalendar,
  });
  const { data: calendars } = useCalendarsQuery({ enabled: hasCalendar });
  const events = useMemo(
    () => eventsOf(data ?? [], calendars ?? [], now),
    [data, calendars, now],
  );
  return {
    hasCalendar,
    events,
    minute: now.getHours() * 60 + now.getMinutes(),
  };
}

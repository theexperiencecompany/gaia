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

/** Today's meetings and the minute it is; unset until a calendar was read, so a day is never called free unseen. */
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
  // Only for the colours, so it is never asked of a calendar that cannot be read.
  const { data: calendars } = useCalendarsQuery({ enabled: Boolean(data) });
  const events = useMemo(
    () => data && eventsOf(data, calendars ?? [], now),
    [data, calendars, now],
  );
  return {
    events,
    minute: now.getHours() * 60 + now.getMinutes(),
  };
}

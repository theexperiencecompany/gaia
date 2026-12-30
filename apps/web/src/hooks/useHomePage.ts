"use client";

import { CONNECT_ACTION_LABEL, getSimpleTimeGreeting } from "@shared/utils";
import { useMemo } from "react";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { useCalendarsQuery } from "@/features/calendar/hooks/useCalendarsQuery";
import { useUpcomingEventsQuery } from "@/features/calendar/hooks/useUpcomingEventsQuery";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { useUnreadEmailsQuery } from "@/features/mail/hooks/useUnreadEmailsQuery";
import { useTodoData } from "@/features/todo/hooks/useTodoData";
import { useWorkflows } from "@/features/workflows/hooks/useWorkflows";

// Shared filter object matching InboxTodosView so both views dedupe onto one request.
const INCOMPLETE_TODO_FILTERS = { completed: false } as const;

export function useHomePage() {
  const user = useCurrentUser();
  const { counts: todoCounts, loading: todosLoading } = useTodoData({
    filters: INCOMPLETE_TODO_FILTERS,
  });
  const { getIntegrationStatus } = useIntegrations();

  // Check integrations. The state (not just the boolean) drives the CTA verb, so
  // an integration whose grant died offers Reconnect instead of a first-time Connect.
  const calendarState =
    getIntegrationStatus("googlecalendar")?.connectionState ?? "disconnected";
  const gmailState =
    getIntegrationStatus("gmail")?.connectionState ?? "disconnected";
  const isCalendarConnected = calendarState === "connected";
  const isGmailConnected = gmailState === "connected";

  const { data: events, isLoading: eventsLoading } = useUpcomingEventsQuery(
    50,
    {
      enabled: isCalendarConnected,
    },
  );
  const { data: calendars, isLoading: calendarsLoading } = useCalendarsQuery({
    enabled: isCalendarConnected,
  });
  const {
    data: unreadEmailsData,
    isLoading: emailsLoading,
    fetchNextPage: fetchMoreEmails,
    hasNextPage: hasMoreEmails,
    isFetchingNextPage: emailsFetchingMore,
  } = useUnreadEmailsQuery(10, { enabled: isGmailConnected });
  const unreadEmails = useMemo(
    () => unreadEmailsData?.pages.flatMap((p) => p.messages) ?? [],
    [unreadEmailsData],
  );
  const { workflows, isLoading: workflowsLoading } = useWorkflows(true);

  const todaysMeetings = useMemo(() => {
    if (!events?.length) return 0;
    const today = new Date().toDateString();
    let count = 0;
    for (const e of events) {
      const startDate = e.start.dateTime || e.start.date;
      if (startDate && new Date(startDate).toDateString() === today) {
        count += 1;
      }
    }
    return count;
  }, [events]);

  const activeWorkflows = useMemo(
    () => workflows?.filter((w) => w.activated === true).length || 0,
    [workflows],
  );
  const tasksDue = todoCounts?.today || 0;
  const overdueTodosCount = todoCounts?.overdue || 0;
  const unreadEmailsCount = unreadEmails.length;

  const simpleGreeting = useMemo(() => getSimpleTimeGreeting(), []);
  const isLoading =
    todosLoading ||
    eventsLoading ||
    calendarsLoading ||
    workflowsLoading ||
    emailsLoading;

  // Only show "today" if there are actual time-bound items (meetings or tasks due today)
  const hasTodayItems = todaysMeetings > 0 || tasksDue > 0;
  const hasData =
    hasTodayItems ||
    overdueTodosCount > 0 ||
    unreadEmailsCount > 0 ||
    activeWorkflows > 0;

  return {
    user,
    simpleGreeting,
    isLoading,
    hasData,
    hasTodayItems,
    counts: {
      todaysMeetings,
      tasksDue,
      overdueTodosCount,
      unreadEmailsCount,
      activeWorkflows,
    },
    events,
    calendars,
    unreadEmails,
    workflows,
    isCalendarConnected,
    isGmailConnected,
    calendarConnectLabel: CONNECT_ACTION_LABEL[calendarState],
    gmailConnectLabel: CONNECT_ACTION_LABEL[gmailState],
    emailsLoading,
    fetchMoreEmails,
    hasMoreEmails,
    emailsFetchingMore,
  };
}

import type { DashboardH } from "./dashboard.types";
import { DashboardMessage } from "./dashboard.types";
import { BaseCard } from "./dashboardCards";
import type { CalendarEvent, CalendarItem } from "./dashboardData";
import {
  CONNECT_ACTION_LABEL,
  eventColor,
  eventTime,
  formatDate,
  type integrationState,
  isEventPassed,
} from "./dashboardData";

// ---------------------------------------------------------------------------
// Upcoming events
// ---------------------------------------------------------------------------

export const UpcomingEventsCard = (
  h: DashboardH,
  events: readonly CalendarEvent[],
  calendars: readonly CalendarItem[],
  state: ReturnType<typeof integrationState>,
) => {
  const isConnected = state === "connected";
  const connectLabel = CONNECT_ACTION_LABEL[state];

  const eventsByDay: Record<string, CalendarEvent[]> = {};
  for (const event of events) {
    let eventDate: string;
    if (event.start.date !== null && event.start.date !== undefined) {
      eventDate = event.start.date;
    } else if (
      event.start.dateTime !== null &&
      event.start.dateTime !== undefined
    ) {
      eventDate = new Date(event.start.dateTime).toISOString().slice(0, 10);
    } else {
      continue;
    }
    if (!eventsByDay[eventDate]) eventsByDay[eventDate] = [];
    eventsByDay[eventDate].push(event);
  }
  const getSortDate = (event: CalendarEvent) =>
    new Date(event.start.dateTime ?? event.start.date ?? "").getTime();
  for (const day of Object.values(eventsByDay)) {
    day.sort((a, b) => getSortDate(a) - getSortDate(b));
  }

  const hasEvents = Object.keys(eventsByDay).length > 0;

  return BaseCard(h, {
    title: "Upcoming events",
    icon: "CalendarUpload01",
    isEmpty: !hasEvents,
    emptyMessage: "No upcoming events",
    isConnected,
    connect: {
      icon: "calendar",
      title: `${connectLabel} Your Calendar`,
      description: "Manage events and view your schedule",
      button: connectLabel,
    },
    hasMenu: true,
    children: h.div.class("space-y-6 p-4").children(
      Object.entries(eventsByDay).map(([dateString, dayEvents], index) =>
        h.div
          .key(dateString)
          .class("flex gap-4")
          .children(
            h.div
              .class("w-1/5 flex-shrink-0")
              .children(
                h.div
                  .class("sticky top-0 z-10 px-2 pt-1")
                  .children(
                    h.span
                      .class(
                        `text-sm ${
                          index === 0 ? "text-primary" : "text-foreground-300"
                        }`,
                      )
                      .children(formatDate(dateString)),
                  ),
              ),
            h.div.class("flex-1 space-y-2").children(
              dayEvents.map((event) => {
                const isPassed = isEventPassed(event);
                return h.button
                  .key(event.id)
                  .attr("type", "button")
                  .attr("aria-label", `Event ${event.summary ?? ""}`)
                  .class(
                    "relative flex w-full cursor-pointer items-start gap-2 rounded-lg p-2 pl-5 text-left transition-colors hover:bg-zinc-700/30",
                  )
                  .style({
                    backgroundColor: `${eventColor(event, calendars)}10`,
                  })
                  .on("click", () => {
                    if (typeof window !== "undefined") {
                      window.location.assign("/calendar");
                    }
                    return DashboardMessage.Opened();
                  })
                  .children(
                    h.div
                      .class("absolute top-0 left-1 flex h-full items-center")
                      .children(
                        h.div
                          .class(
                            "mt-0.5 h-[80%] w-1 flex-shrink-0 rounded-full",
                          )
                          .style({
                            backgroundColor: eventColor(event, calendars),
                            opacity: isPassed ? "0.5" : "1",
                          }),
                      ),
                    h.div
                      .class("min-w-0 flex-1")
                      .children(
                        h.div
                          .class(
                            `text-base leading-tight font-medium ${
                              isPassed ? "text-zinc-500" : "text-white"
                            }`,
                          )
                          .children(event.summary ?? ""),
                        h.div
                          .class(
                            `mt-0.5 text-xs ${
                              isPassed ? "text-zinc-600" : "text-zinc-400"
                            }`,
                          )
                          .children(
                            event.start.dateTime !== null &&
                              event.start.dateTime !== undefined &&
                              event.end.dateTime !== null &&
                              event.end.dateTime !== undefined
                              ? eventTime(
                                  event.start.dateTime,
                                  event.end.dateTime,
                                )
                              : "All day",
                          ),
                      ),
                  );
              }),
            ),
          ),
      ),
    ),
  });
};

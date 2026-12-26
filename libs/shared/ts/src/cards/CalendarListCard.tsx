import { Box, ScrollShadow, Text } from "@card-kit";
import type { CalendarFetchDataCard } from "../api/generated";
import {
  formatDateWithRelative,
  formatTimeRange,
  isDateOnly,
} from "../tool-utils/calendar-date-utils";
import { GoogleCalendarIcon } from "./brand-icons";
import { CollapsibleList } from "./CollapsibleList";
import { DEFAULT_EVENT_COLOR, groupFetchedByDay } from "./calendar-events";
import { surfaceVariants } from "./surface";

interface CalendarListProps {
  events?: CalendarFetchDataCard["data"] | null;
  isCollapsible?: boolean;
}

export function CalendarListCard({
  events,
  isCollapsible = true,
}: Readonly<CalendarListProps>) {
  if (events && events.length > 0) {
    const content = (
      <Box
        className={surfaceVariants({
          className: "w-full max-w-md text-ink-strong",
        })}
      >
        <ScrollShadow className="mt-2 max-h-100 space-y-3">
          {groupFetchedByDay(events).map(([dateString, dayEvents]) => (
            <Box key={dateString} className="space-y-3">
              <Box className="relative flex items-center">
                <Box className="flex-1 border-t border-line-strong" />
                <Text className="px-3 text-xs text-ink-faint">
                  {formatDateWithRelative(dateString)}
                </Text>
                <Box className="flex-1 border-t border-line-strong" />
              </Box>

              <Box className="space-y-2">
                {dayEvents.map((event) => {
                  const eventColor =
                    event.background_color || DEFAULT_EVENT_COLOR;
                  let timeLabel = "";
                  if (isDateOnly(event.start_time)) {
                    timeLabel = "All day";
                  } else if (
                    event.start_time?.includes("T") &&
                    event.end_time
                  ) {
                    timeLabel = formatTimeRange(
                      event.start_time,
                      event.end_time,
                    );
                  }

                  return (
                    <Box
                      key={`${event.summary}:${event.start_time}:${event.calendar_name}`}
                      className="relative flex items-start gap-2 rounded-lg p-3 pl-5 transition-colors hover:bg-tint"
                      style={{
                        backgroundColor: `${eventColor}20`,
                      }}
                    >
                      {/* Colored left border pill */}
                      <Box
                        className="absolute inset-y-[10%] left-1 w-1 rounded-full"
                        style={{
                          backgroundColor: eventColor,
                        }}
                      />

                      {/* Event Details */}
                      <Box className="min-w-0 flex-1">
                        {/* Title */}
                        <Box className="text-base leading-tight text-ink-strong">
                          {event.summary}
                        </Box>

                        {/* Time and Calendar Name */}
                        <Box className="mt-1 flex items-center gap-2 text-xs text-ink-muted">
                          {timeLabel && <Text>{timeLabel}</Text>}
                          {event.calendar_name && (
                            <>
                              {timeLabel && (
                                <Text className="text-ink-faint">•</Text>
                              )}
                              <Text className="text-ink-muted">
                                {event.calendar_name}
                              </Text>
                            </>
                          )}
                        </Box>
                      </Box>
                    </Box>
                  );
                })}
              </Box>
            </Box>
          ))}
        </ScrollShadow>
      </Box>
    );

    return (
      <CollapsibleList
        icon={<GoogleCalendarIcon width={20} height={20} />}
        count={events.length}
        label="Event"
        isCollapsible={isCollapsible}
      >
        {content}
      </CollapsibleList>
    );
  }

  return null;
}

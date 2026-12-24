import { Box, ScrollShadow, Text } from "@card-kit";
import type { CalendarOptions } from "../chat";
import {
  bucketDate,
  formatDateWithRelative,
  formatTimeRange,
} from "../tool-utils/calendar-date-utils";
import { EventCard } from "./CalendarEventCard";
import { DEFAULT_EVENT_COLOR, groupByDay } from "./calendar-events";
import { surfaceVariants } from "./surface";

interface CalendarOptionsCardProps {
  calendar_options: CalendarOptions[];
}

function eventTimeDisplay(option: CalendarOptions): string {
  if (option.start?.includes("T") && option.end?.includes("T")) {
    return formatTimeRange(option.start, option.end);
  }
  if (option.is_all_day) return "All day";
  return option.start ?? "All day";
}

/**
 * Read-only render of a legacy create-event proposal restored from history.
 * The interactive add flow moved to HIL approvals; this only replays what an
 * older conversation already showed, so it carries no confirm action.
 */
export function CalendarOptionsCard({
  calendar_options,
}: Readonly<CalendarOptionsCardProps>) {
  const events = calendar_options.filter((option) => option.summary);
  if (events.length === 0) return null;

  return (
    <Box
      className={surfaceVariants({
        className: "w-full max-w-md text-ink-strong",
      })}
    >
      <ScrollShadow className="mt-2 max-h-100 space-y-3">
        {groupByDay(events, (option) =>
          bucketDate(option.start ?? new Date().toISOString()),
        ).map(([dateString, dayEvents]) => (
          <Box key={dateString} className="space-y-3">
            <Box className="relative flex items-center">
              <Box className="flex-1 border-t border-line-strong" />
              <Text className="px-3 text-xs text-ink-faint">
                {formatDateWithRelative(dateString)}
              </Text>
              <Box className="flex-1 border-t border-line-strong" />
            </Box>

            <Box className="space-y-2">
              {dayEvents.map((option) => (
                <EventCard
                  key={`${option.summary}:${option.start ?? ""}:${option.end ?? ""}`}
                  eventColor={option.background_color || DEFAULT_EVENT_COLOR}
                  variant="display"
                >
                  <Box className="text-base leading-tight text-ink-strong">
                    {option.summary}
                  </Box>
                  {option.description && (
                    <Box className="mt-1 text-xs text-ink-muted">
                      {option.description}
                    </Box>
                  )}
                  <Box className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-ink-muted">
                    <Text>{eventTimeDisplay(option)}</Text>
                    {option.calendar_name && (
                      <Text>{option.calendar_name}</Text>
                    )}
                    {option.attendees && option.attendees.length > 0 && (
                      <Text>
                        {option.attendees.length}
                        {option.attendees.length === 1 ? " guest" : " guests"}
                      </Text>
                    )}
                  </Box>
                </EventCard>
              ))}
            </Box>
          </Box>
        ))}
      </ScrollShadow>
    </Box>
  );
}

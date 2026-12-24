import { Box } from "@card-kit";
import type { CalendarListFetchData } from "../chat";
import { DEFAULT_EVENT_COLOR } from "./calendar-events";
import { surfaceVariants } from "./surface";

interface CalendarNamesCardProps {
  calendars: CalendarListFetchData[];
}

/** The calendars the agent listed, read-only. */
export function CalendarNamesCard({
  calendars,
}: Readonly<CalendarNamesCardProps>) {
  const items = calendars.filter((calendar) => calendar.name);
  return (
    <Box
      className={surfaceVariants({
        className: "w-full max-w-md text-ink-strong",
      })}
    >
      <Box className="text-xs font-medium text-ink-muted">Calendars</Box>
      {items.length === 0 ? (
        <Box className="mt-2 text-xs text-ink-faint">
          No calendars in this list.
        </Box>
      ) : (
        <Box className="mt-2 space-y-2">
          {items.map((calendar) => (
            <Box
              key={calendar.id || calendar.name}
              className={surfaceVariants({
                tone: "inset",
                size: "sm",
                className: "flex items-start gap-2",
              })}
            >
              <Box
                aria-hidden
                className="mt-1 size-2 shrink-0 rounded-full"
                style={{
                  backgroundColor:
                    calendar.backgroundColor || DEFAULT_EVENT_COLOR,
                }}
              />
              <Box className="min-w-0">
                <Box className="text-sm leading-tight text-ink">
                  {calendar.name}
                </Box>
                {calendar.description && (
                  <Box className="mt-0.5 text-xs text-ink-faint">
                    {calendar.description}
                  </Box>
                )}
              </Box>
            </Box>
          ))}
        </Box>
      )}
    </Box>
  );
}

import { Box } from "@card-kit";
import type { CalendarListFetchData } from "../chat";
import { DEFAULT_EVENT_COLOR } from "./calendar-events";

interface CalendarNamesCardProps {
  calendars: CalendarListFetchData[];
}

/** The calendars the agent listed, read-only. */
export function CalendarNamesCard({ calendars }: CalendarNamesCardProps) {
  const items = calendars.filter((calendar) => calendar.name);
  return (
    <Box className="w-full max-w-md rounded-2xl bg-card p-4 text-ink-strong">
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
              className="flex items-start gap-2 rounded-2xl bg-inset p-3"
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

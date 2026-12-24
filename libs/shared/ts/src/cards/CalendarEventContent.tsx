import { Box, Text } from "@card-kit";
import type { CalendarDeleteOptions, CalendarEditOptions } from "../chat";
import { formatTimeRange } from "../tool-utils/calendar-date-utils";

type EventData = CalendarEditOptions | CalendarDeleteOptions;

interface EventContentProps {
  event: EventData;
  showOriginal?: boolean; // For edit events, show original vs updated
}

interface EventDisplay {
  summary?: string;
  description?: string;
  timeDisplay?: string;
}

function resolveEditUpdated(editEvent: CalendarEditOptions): EventDisplay {
  let timeDisplay: string;
  if (editEvent.start && editEvent.end) {
    timeDisplay = formatTimeRange(editEvent.start, editEvent.end);
  } else if (editEvent.is_all_day !== undefined && editEvent.is_all_day) {
    timeDisplay = "All day";
  } else if (
    editEvent.original_start?.dateTime &&
    editEvent.original_end?.dateTime
  ) {
    timeDisplay = formatTimeRange(
      editEvent.original_start.dateTime,
      editEvent.original_end.dateTime,
    );
  } else {
    timeDisplay = "All day";
  }

  return {
    summary: editEvent.summary || editEvent.original_summary,
    description:
      editEvent.description !== undefined
        ? editEvent.description
        : editEvent.original_description,
    timeDisplay,
  };
}

function resolveEditOriginal(editEvent: CalendarEditOptions): EventDisplay {
  const timeDisplay =
    editEvent.original_start?.dateTime && editEvent.original_end?.dateTime
      ? formatTimeRange(
          editEvent.original_start.dateTime,
          editEvent.original_end.dateTime,
        )
      : "All day";

  return {
    summary: editEvent.original_summary,
    description: editEvent.original_description,
    timeDisplay,
  };
}

function resolveDelete(deleteEvent: CalendarDeleteOptions): EventDisplay {
  const timeDisplay =
    deleteEvent.start?.dateTime && deleteEvent.end?.dateTime
      ? formatTimeRange(deleteEvent.start.dateTime, deleteEvent.end.dateTime)
      : "All day";

  return {
    summary: deleteEvent.summary,
    description: deleteEvent.description,
    timeDisplay,
  };
}

function resolveEventDisplay(
  event: EventData,
  showOriginal: boolean,
): EventDisplay {
  if (event.action === "delete") return resolveDelete(event);
  return showOriginal ? resolveEditOriginal(event) : resolveEditUpdated(event);
}

export const EventContent = ({
  event,
  showOriginal = false,
}: EventContentProps) => {
  // Determine what to display based on event type
  const { summary, description, timeDisplay } = resolveEventDisplay(
    event,
    showOriginal,
  );

  return (
    <>
      <Box className="text-base leading-tight text-ink-strong">{summary}</Box>
      {description && (
        <Box className="mt-1 text-xs text-ink-muted">{description}</Box>
      )}
      <Box className="mt-1 flex items-center gap-2 text-xs text-ink-muted">
        <Text>{timeDisplay}</Text>
      </Box>
    </>
  );
};

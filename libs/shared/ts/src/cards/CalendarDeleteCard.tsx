import { Box, Button, ScrollShadow, Text } from "@card-kit";
import { calendarApi, toast } from "@card-kit/app";
import { Cancel01Icon, Tick02Icon } from "@icons";
import { useState } from "react";
import type { CalendarDeleteOptions } from "../chat";
import { formatDateWithRelative } from "../tool-utils/calendar-date-utils";
import { EventCard, type EventStatus } from "./CalendarEventCard";
import { EventContent } from "./CalendarEventContent";
import {
  DEFAULT_EVENT_COLOR,
  deleteEventPayload,
  groupByDay,
  startDay,
} from "./calendar-events";
import { surfaceVariants } from "./surface";

interface CalendarDeleteCardProps {
  calendar_delete_options: CalendarDeleteOptions[];
}

export function CalendarDeleteCard({
  calendar_delete_options,
}: Readonly<CalendarDeleteCardProps>) {
  const [eventStatuses, setEventStatuses] = useState<
    Record<string, EventStatus>
  >({});
  const [isConfirmingAll, setIsConfirmingAll] = useState(false);

  if (!calendar_delete_options?.length) return null;

  const handleDelete = async (event: CalendarDeleteOptions) => {
    const key = event.event_id;
    try {
      setEventStatuses((prev) => ({ ...prev, [key]: "loading" }));
      await calendarApi.deleteEventByAgent(deleteEventPayload(event));
      setEventStatuses((prev) => ({ ...prev, [key]: "completed" }));
    } catch (error) {
      console.error("Error deleting event:", error);
      setEventStatuses((prev) => ({ ...prev, [key]: "idle" }));
      toast.error("Failed to delete event");
    }
  };

  const handleDeleteAll = async () => {
    setIsConfirmingAll(true);
    const pendingEvents = calendar_delete_options.filter(
      (event) => eventStatuses[event.event_id] !== "completed",
    );

    try {
      await Promise.all(pendingEvents.map((event) => handleDelete(event)));
    } catch (error) {
      console.error("Error deleting events:", error);
      toast.error("Failed to delete all events");
    } finally {
      setIsConfirmingAll(false);
    }
  };

  const allCompleted = calendar_delete_options.every(
    (event) => eventStatuses[event.event_id] === "completed",
  );

  const hasCompletedEvents = calendar_delete_options.some(
    (event) => eventStatuses[event.event_id] === "completed",
  );

  const confirmAllLabel = hasCompletedEvents
    ? "Delete Remaining"
    : "Delete All Events";

  return (
    <Box
      className={surfaceVariants({
        className: "w-full max-w-md text-ink-strong",
      })}
    >
      <ScrollShadow className="mt-2 max-h-100 space-y-3">
        {groupByDay(calendar_delete_options, (event) =>
          startDay(event.start),
        ).map(([dateString, events]) => (
          <Box key={dateString} className="space-y-3">
            <Box className="relative flex items-center">
              <Box className="flex-1 border-t border-line-strong" />
              <Text className="px-3 text-xs text-ink-faint">
                {formatDateWithRelative(dateString)}
              </Text>
              <Box className="flex-1 border-t border-line-strong" />
            </Box>

            <Box className="space-y-2">
              {events.map((event) => {
                const status = eventStatuses[event.event_id] || "idle";
                const eventColor =
                  event.background_color || DEFAULT_EVENT_COLOR;

                return (
                  <EventCard
                    key={event.event_id}
                    eventColor={eventColor}
                    status={status}
                    variant="action"
                    buttonColor="danger"
                    completedLabel="Deleted"
                    icon={Cancel01Icon}
                    onAction={() => handleDelete(event)}
                  >
                    <EventContent event={event} />
                  </EventCard>
                );
              })}
            </Box>
          </Box>
        ))}
      </ScrollShadow>

      {calendar_delete_options.length > 1 && (
        <Button
          className="mt-3"
          variant="danger"
          fullWidth
          isDisabled={allCompleted}
          isPending={isConfirmingAll}
          onPress={handleDeleteAll}
        >
          {allCompleted ? (
            <>
              <Tick02Icon width={22} />
              All Deleted
            </>
          ) : (
            confirmAllLabel
          )}
        </Button>
      )}
    </Box>
  );
}

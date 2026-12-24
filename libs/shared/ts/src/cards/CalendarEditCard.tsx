import { Box, Button, ScrollShadow, Text } from "@card-kit";
import { calendarApi, toast } from "@card-kit/app";
import { CalendarCheckIn01Icon, Tick02Icon } from "@icons";
import { useState } from "react";
import type { CalendarEditOptions } from "../chat";
import { formatDateWithRelative } from "../tool-utils/calendar-date-utils";
import { EventCard, type EventStatus } from "./CalendarEventCard";
import { EventContent } from "./CalendarEventContent";
import {
  DEFAULT_EVENT_COLOR,
  editEventPayload,
  groupByDay,
  hasEventChanges,
  startDay,
} from "./calendar-events";
import { surfaceVariants } from "./surface";

interface CalendarEditCardProps {
  calendar_edit_options: CalendarEditOptions[];
}

export function CalendarEditCard({
  calendar_edit_options,
}: Readonly<CalendarEditCardProps>) {
  const [eventStatuses, setEventStatuses] = useState<
    Record<string, EventStatus>
  >({});
  const [isConfirmingAll, setIsConfirmingAll] = useState(false);

  if (!calendar_edit_options?.length) return null;

  const handleEdit = async (event: CalendarEditOptions) => {
    const key = event.event_id;
    try {
      setEventStatuses((prev) => ({ ...prev, [key]: "loading" }));
      await calendarApi.updateEventByAgent(editEventPayload(event));
      setEventStatuses((prev) => ({ ...prev, [key]: "completed" }));
    } catch (error) {
      console.error("Error updating event:", error);
      setEventStatuses((prev) => ({ ...prev, [key]: "idle" }));
      toast.error("Failed to update event");
    }
  };

  const handleEditAll = async () => {
    setIsConfirmingAll(true);
    const pendingEvents = calendar_edit_options.filter(
      (event) => eventStatuses[event.event_id] !== "completed",
    );

    try {
      await Promise.all(pendingEvents.map((event) => handleEdit(event)));
    } catch (error) {
      console.error("Error updating events:", error);
      toast.error("Failed to update all events");
    } finally {
      setIsConfirmingAll(false);
    }
  };

  const allCompleted = calendar_edit_options.every(
    (event) => eventStatuses[event.event_id] === "completed",
  );

  const hasCompletedEvents = calendar_edit_options.some(
    (event) => eventStatuses[event.event_id] === "completed",
  );

  return (
    <Box
      className={surfaceVariants({
        className: "w-full max-w-md text-ink-strong",
      })}
    >
      <ScrollShadow className="mt-2 max-h-100 space-y-3">
        {groupByDay(calendar_edit_options, (event) =>
          startDay(event.original_start),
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
                const showChanges = hasEventChanges(event);

                return (
                  <Box key={event.event_id} className="space-y-2">
                    {status !== "completed" && showChanges && (
                      <EventCard
                        eventColor={eventColor}
                        label="Current Event"
                        variant="display"
                        opacity={0.6}
                      >
                        <EventContent event={event} showOriginal />
                      </EventCard>
                    )}

                    <EventCard
                      eventColor={eventColor}
                      status={status}
                      label={
                        status === "completed" ? undefined : "Updated Event"
                      }
                      variant="action"
                      buttonColor="primary"
                      completedLabel="Updated"
                      icon={CalendarCheckIn01Icon}
                      onAction={() => handleEdit(event)}
                      isDotted={showChanges && status !== "completed"}
                    >
                      <EventContent event={event} />
                    </EventCard>
                  </Box>
                );
              })}
            </Box>
          </Box>
        ))}
      </ScrollShadow>

      {calendar_edit_options.length > 1 && (
        <Button
          className="mt-3"
          variant="primary"
          fullWidth
          isDisabled={allCompleted}
          isPending={isConfirmingAll}
          onPress={handleEditAll}
        >
          {allCompleted ? (
            <>
              <Tick02Icon width={22} />
              All Updated
            </>
          ) : hasCompletedEvents ? (
            "Update Remaining"
          ) : (
            "Update All Events"
          )}
        </Button>
      )}
    </Box>
  );
}

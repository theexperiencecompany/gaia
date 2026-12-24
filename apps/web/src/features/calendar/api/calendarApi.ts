import type {
  EventDeleteRequest,
  EventUpdateRequest,
} from "@shared/api/generated";
import { api } from "@/lib/api/typed";
import type { CalendarItem } from "@/types/api/calendarApiTypes";
import { asGoogleCalendarEvent } from "@/types/features/calendarTypes";

export const calendarApi = {
  // Fetch available calendars
  fetchCalendars: async (): Promise<CalendarItem[]> => {
    const response = await api.get("/api/v1/calendar/list", { silent: true });

    return response.items;
  },

  // Delete event via agent tool (unified endpoint)
  deleteEventByAgent: (
    deletePayload: EventDeleteRequest,
    options?: { silent?: boolean },
  ) =>
    api.delete("/api/v1/calendar/event", {
      body: deletePayload,
      successMessage: options?.silent
        ? undefined
        : "Event deleted successfully!",
      errorMessage: "Failed to delete event",
    }),

  // Update event via agent tool (unified endpoint)
  updateEventByAgent: async (updatePayload: EventUpdateRequest) =>
    asGoogleCalendarEvent(
      await api.put("/api/v1/calendar/event", {
        body: updatePayload,
        successMessage: "Event updated successfully!",
        errorMessage: "Failed to update event",
      }),
    ),
};

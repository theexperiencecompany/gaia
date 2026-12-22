import { useCallback, useEffect, useRef, useState } from "react";
import { calendarApi } from "@/features/calendar/api/calendarApi";
import { getBrowserTimezone } from "@/lib/timezone";
import { toast } from "@/lib/toast";
import type {
  GoogleCalendarEvent,
  RecurrenceData,
} from "@/types/features/calendarTypes";
import {
  dateTimeLocalToISO,
  isoToDateTimeLocal,
  toDateTimeLocalString,
} from "@/utils/date/dateTimeLocalUtils";

const buildRecurrencePayload = (
  type: string,
  customDays: string[],
): RecurrenceData | undefined => {
  if (type === "none") return undefined;

  if (type === "custom" && customDays.length > 0) {
    return {
      rrule: {
        frequency: "WEEKLY",
        by_day: customDays,
      },
    };
  }

  const recurrenceMap: Record<string, RecurrenceData> = {
    daily: { rrule: { frequency: "DAILY" } },
    weekdays: {
      rrule: { frequency: "WEEKLY", by_day: ["MO", "TU", "WE", "TH", "FR"] },
    },
    weekly: { rrule: { frequency: "WEEKLY" } },
    monthly: { rrule: { frequency: "MONTHLY" } },
    yearly: { rrule: { frequency: "YEARLY" } },
  };

  return recurrenceMap[type];
};

const getEventTimezone = (event: GoogleCalendarEvent): string =>
  // Preserve original event timezone if available, otherwise use user's current timezone
  event.start?.timeZone || event.end?.timeZone || getBrowserTimezone();

// For all-day events, use just the date part; for timed events, ISO with timezone.
const resolveDatePart = (value: string): string =>
  value.includes("T") ? value.split("T")[0] : value;

const resolveEventDates = (
  isAllDay: boolean,
  startDate: string,
  endDate: string,
): { start: string; end: string } =>
  isAllDay
    ? { start: resolveDatePart(startDate), end: resolveDatePart(endDate) }
    : {
        start: dateTimeLocalToISO(startDate),
        end: dateTimeLocalToISO(endDate),
      };

/** The form fields an event fills. */
interface EventForm {
  summary: string;
  description: string;
  startDate: string;
  endDate: string;
  isAllDay: boolean;
}

/** What an edit saves: one text field, or the dates, which go together so neither is lost. */
type EventEdit = "summary" | "description" | "dates" | "isAllDay";

const formOf = (event: GoogleCalendarEvent): EventForm => {
  const start = event.start?.dateTime || event.start?.date;
  const end = event.end?.dateTime || event.end?.date;
  return {
    summary: event.summary || "",
    description: event.description || "",
    startDate: start ? isoToDateTimeLocal(start) : "",
    endDate: end ? isoToDateTimeLocal(end) : "",
    isAllDay: !!event.start?.date,
  };
};

const buildUpdatePayload = (
  edit: EventEdit,
  form: EventForm,
  selectedEvent: GoogleCalendarEvent,
  selectedCalendarId: string,
): Record<string, unknown> => {
  const payload: Record<string, unknown> = {
    event_id: selectedEvent.id,
    calendar_id: selectedEvent.calendarId || selectedCalendarId || "primary",
  };

  if (edit === "summary" || edit === "description") {
    payload[edit] = form[edit];
  } else {
    const { isAllDay, startDate, endDate } = form;
    if (edit === "isAllDay") payload.is_all_day = isAllDay;
    Object.assign(payload, resolveEventDates(isAllDay, startDate, endDate));
    if (!isAllDay) payload.timezone = getEventTimezone(selectedEvent);
  }

  return payload;
};

/** The event sidebar's form; saved changes reach the calendar through the server's calendar push. */
export const useEventSidebar = () => {
  const [isOpen, setIsOpen] = useState(false);
  const [selectedEvent, setSelectedEvent] =
    useState<GoogleCalendarEvent | null>(null);
  const [isCreating, setIsCreating] = useState(false);

  const [summary, setSummary] = useState("");
  const [description, setDescription] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [isAllDay, setIsAllDay] = useState(false);
  const [selectedCalendarId, setSelectedCalendarId] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [recurrenceType, setRecurrenceType] = useState<string>("none");
  const [customRecurrenceDays, setCustomRecurrenceDays] = useState<string[]>(
    [],
  );

  const summaryTimeoutRef = useRef<NodeJS.Timeout | null>(null);
  const descriptionTimeoutRef = useRef<NodeJS.Timeout | null>(null);
  const dateTimeoutRef = useRef<NodeJS.Timeout | null>(null);

  const resetForm = useCallback(() => {
    setSummary("");
    setDescription("");
    setStartDate("");
    setEndDate("");
    setIsAllDay(false);
    setSelectedCalendarId("");
    setSelectedEvent(null);
    setIsCreating(false);
    setRecurrenceType("none");
    setCustomRecurrenceDays([]);
  }, []);

  // Sync the local form state with an event returned by the API.
  const syncFormFromEvent = useCallback((event: GoogleCalendarEvent) => {
    const form = formOf(event);
    setSelectedEvent(event);
    setSummary(form.summary);
    setDescription(form.description);
    if (form.startDate) setStartDate(form.startDate);
    if (form.endDate) setEndDate(form.endDate);
    setIsAllDay(form.isAllDay);
  }, []);

  /** Take the server's answer to a save, except in a field edited since sent left. */
  const applySavedEvent = useCallback(
    (event: GoogleCalendarEvent, sent: EventForm) => {
      const saved = formOf(event);
      const unlessEdited =
        <K extends keyof EventForm>(field: K) =>
        (current: EventForm[K]) =>
          current === sent[field] ? saved[field] : current;
      setSelectedEvent((current) =>
        current?.id === event.id ? event : current,
      );
      setSummary(unlessEdited("summary"));
      setDescription(unlessEdited("description"));
      setStartDate(unlessEdited("startDate"));
      setEndDate(unlessEdited("endDate"));
      setIsAllDay(unlessEdited("isAllDay"));
    },
    [],
  );

  const openForEvent = useCallback(
    (event: GoogleCalendarEvent) => {
      syncFormFromEvent(event);
      setIsCreating(false);
      setIsOpen(true);
    },
    [syncFormFromEvent],
  );

  const openForCreate = useCallback(
    (selectedDate?: Date) => {
      resetForm();
      setIsCreating(true);
      setIsOpen(true);

      let now: Date;

      if (selectedDate && selectedDate instanceof Date) {
        // Use the selected date but set a reasonable time
        now = new Date(selectedDate);

        // Validate the date is valid
        if (Number.isNaN(now.getTime())) {
          console.error("Invalid selectedDate received, using current date");
          now = new Date();
        }

        now.setHours(9); // Default to 9 AM
        now.setMinutes(0);
        now.setSeconds(0);
        now.setMilliseconds(0);
      } else {
        // If no date provided, use current time and round to nearest 15 minutes
        now = new Date();
        const currentMinutes = now.getMinutes();
        const roundedMinutes = Math.ceil(currentMinutes / 15) * 15;

        if (roundedMinutes === 60) {
          now.setHours(now.getHours() + 1);
          now.setMinutes(0);
        } else {
          now.setMinutes(roundedMinutes);
        }
        now.setSeconds(0);
        now.setMilliseconds(0);
      }

      // Validate that now is a valid date before using it
      if (Number.isNaN(now.getTime())) {
        console.error("Invalid date after processing, aborting");
        return;
      }

      const start = toDateTimeLocalString(now);
      const end = toDateTimeLocalString(
        new Date(now.getTime() + 60 * 60 * 1000),
      );

      setStartDate(start);
      setEndDate(end);
    },
    [resetForm],
  );

  const close = useCallback(() => {
    setIsOpen(false);
    setTimeout(resetForm, 300);
  }, [resetForm]);

  const saveEdit = useCallback(
    async (edit: EventEdit, changed: Partial<EventForm>) => {
      if (!selectedEvent || isCreating) return;
      const sent = {
        summary,
        description,
        startDate,
        endDate,
        isAllDay,
        ...changed,
      };

      setIsSaving(true);
      try {
        const updatePayload = buildUpdatePayload(
          edit,
          sent,
          selectedEvent,
          selectedCalendarId,
        );

        const updatedEvent = await calendarApi.updateEventByAgent(
          updatePayload as Parameters<typeof calendarApi.updateEventByAgent>[0],
        );

        applySavedEvent(updatedEvent, sent);
      } catch (error) {
        console.error("Event update error:", error);
        const errorMsg =
          error instanceof Error ? error.message : "Failed to update event";
        toast.error(errorMsg);
      } finally {
        setIsSaving(false);
      }
    },
    [
      selectedEvent,
      isCreating,
      selectedCalendarId,
      summary,
      description,
      startDate,
      endDate,
      isAllDay,
      applySavedEvent,
    ],
  );

  const handleSummaryChange = useCallback(
    (value: string) => {
      setSummary(value);

      if (summaryTimeoutRef.current) {
        clearTimeout(summaryTimeoutRef.current);
      }

      if (!isCreating) {
        summaryTimeoutRef.current = setTimeout(() => {
          saveEdit("summary", { summary: value });
        }, 800);
      }
    },
    [isCreating, saveEdit],
  );

  const handleDescriptionChange = useCallback(
    (value: string) => {
      setDescription(value);

      if (descriptionTimeoutRef.current) {
        clearTimeout(descriptionTimeoutRef.current);
      }

      if (!isCreating) {
        descriptionTimeoutRef.current = setTimeout(() => {
          saveEdit("description", { description: value });
        }, 1000);
      }
    },
    [isCreating, saveEdit],
  );

  const handleDateChange = useCallback(
    (field: "start" | "end", value: string) => {
      const dates =
        field === "start"
          ? { startDate: value, endDate }
          : { startDate, endDate: value };
      setStartDate(dates.startDate);
      setEndDate(dates.endDate);

      if (dateTimeoutRef.current) {
        clearTimeout(dateTimeoutRef.current);
      }

      if (!isCreating) {
        dateTimeoutRef.current = setTimeout(() => {
          // Validate only when actually saving
          if (
            dates.startDate &&
            dates.endDate &&
            new Date(dates.startDate) >= new Date(dates.endDate)
          ) {
            toast.error(
              field === "start"
                ? "Start time must be before end time"
                : "End time must be after start time",
            );
            return;
          }

          saveEdit("dates", dates);
        }, 1000);
      }
    },
    [isCreating, startDate, endDate, saveEdit],
  );

  const handleAllDayChange = useCallback(
    (value: boolean) => {
      setIsAllDay(value);

      if (!isCreating) {
        // Immediately trigger update for all-day toggle
        saveEdit("isAllDay", { isAllDay: value });
      }
    },
    [isCreating, saveEdit],
  );

  const handleCalendarChange = useCallback(
    async (calendarId: string) => {
      setSelectedCalendarId(calendarId);

      if (isCreating || !selectedEvent) return;

      const oldCalendarId = selectedEvent.calendarId || "primary";
      if (oldCalendarId === calendarId) return;

      setIsSaving(true);
      try {
        const originalTimezone = getEventTimezone(selectedEvent);
        const { start, end } = resolveEventDates(isAllDay, startDate, endDate);

        const createPayload = {
          summary,
          description,
          is_all_day: isAllDay,
          start,
          end,
          calendar_id: calendarId,
          timezone: originalTimezone, // Preserve original timezone
        };

        // Create in new calendar first
        const newEvent = await calendarApi.createEventDefault(createPayload);

        // Delete from old calendar
        await calendarApi.deleteEventByAgent({
          event_id: selectedEvent.id,
          calendar_id: oldCalendarId,
          summary: selectedEvent.summary,
        });

        // Update local state with the new event and sync all form fields
        syncFormFromEvent(newEvent);
        setSelectedCalendarId(newEvent.calendarId || calendarId);

        toast.success("Event moved to new calendar");
      } catch (error) {
        console.error("Calendar change error:", error);
        const errorMsg =
          error instanceof Error
            ? error.message
            : "Failed to move event to new calendar";
        toast.error(errorMsg);
        setSelectedCalendarId(selectedEvent.calendarId || "primary");
      } finally {
        setIsSaving(false);
      }
    },
    [
      isCreating,
      selectedEvent,
      summary,
      description,
      isAllDay,
      startDate,
      endDate,
      syncFormFromEvent,
    ],
  );

  const handleCreate = useCallback(async () => {
    if (!summary.trim()) {
      toast.error("Event title is required");
      return;
    }

    if (new Date(startDate) >= new Date(endDate)) {
      toast.error("End time must be after start time");
      return;
    }

    if (!selectedCalendarId) {
      toast.error("Please select a calendar");
      return;
    }

    setIsSaving(true);
    try {
      const recurrence = buildRecurrencePayload(
        recurrenceType,
        customRecurrenceDays,
      );

      const payload = {
        summary,
        description,
        is_all_day: isAllDay,
        start: isAllDay
          ? startDate.split("T")[0]
          : dateTimeLocalToISO(startDate),
        end: isAllDay ? endDate.split("T")[0] : dateTimeLocalToISO(endDate),
        calendar_id: selectedCalendarId || "primary",
        timezone: getBrowserTimezone(),
        ...(recurrence && { recurrence }),
      };

      await calendarApi.createEventDefault(payload);

      close();
      toast.success("Event created successfully");
    } catch (error) {
      console.error("Event creation error:", error);
      toast.error("Failed to create event");
    } finally {
      setIsSaving(false);
    }
  }, [
    summary,
    description,
    isAllDay,
    startDate,
    endDate,
    selectedCalendarId,
    recurrenceType,
    customRecurrenceDays,
    close,
  ]);

  const handleDelete = useCallback(async () => {
    if (!selectedEvent || isCreating) return;

    setIsSaving(true);
    try {
      await calendarApi.deleteEventByAgent({
        event_id: selectedEvent.id,
        calendar_id:
          selectedEvent.calendarId || selectedCalendarId || "primary",
        summary: selectedEvent.summary,
      });

      close();
    } catch (error) {
      console.error("Event deletion error:", error);
    } finally {
      setIsSaving(false);
    }
  }, [selectedEvent, isCreating, selectedCalendarId, close]);

  useEffect(() => {
    return () => {
      if (summaryTimeoutRef.current) clearTimeout(summaryTimeoutRef.current);
      if (descriptionTimeoutRef.current)
        clearTimeout(descriptionTimeoutRef.current);
      if (dateTimeoutRef.current) clearTimeout(dateTimeoutRef.current);
    };
  }, []);

  return {
    isOpen,
    selectedEvent,
    isCreating,
    summary,
    description,
    startDate,
    endDate,
    isAllDay,
    selectedCalendarId,
    isSaving,
    recurrenceType,
    customRecurrenceDays,
    setIsAllDay: handleAllDayChange,
    setSelectedCalendarId: handleCalendarChange,
    setRecurrenceType,
    setCustomRecurrenceDays,
    handleSummaryChange,
    handleDescriptionChange,
    handleDateChange,
    handleCreate,
    handleDelete,
    openForEvent,
    openForCreate,
    close,
  };
};

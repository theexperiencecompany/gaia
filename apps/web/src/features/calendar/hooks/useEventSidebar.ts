import { addDays, subDays } from "date-fns";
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
  fromDateTimeLocalString,
  getEndOfDay,
  isoToDateTimeLocal,
  toDateTimeLocalString,
} from "@/utils/date/dateTimeLocalUtils";

/** The form fields an event fills. */
interface EventForm {
  summary: string;
  description: string;
  startDate: string;
  endDate: string;
  isAllDay: boolean;
}

type EventDates = Pick<EventForm, "startDate" | "endDate">;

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

/** A form date's day, moved by whole days. */
const dayOf = (value: string, movedBy = 0): string =>
  toDateTimeLocalString(addDays(fromDateTimeLocalString(value), movedBy)).split(
    "T",
  )[0];

/**
 * Form dates as the calendar API takes them: an instant, or a bare day when all-day. The form
 * holds an all-day event's last day; the API's end is the day after it.
 */
const resolveEventDates = (
  isAllDay: boolean,
  { startDate, endDate }: Partial<EventDates>,
): { start?: string; end?: string } => ({
  ...(startDate && {
    start: isAllDay ? dayOf(startDate) : dateTimeLocalToISO(startDate),
  }),
  ...(endDate && {
    end: isAllDay ? dayOf(endDate, 1) : dateTimeLocalToISO(endDate),
  }),
});

const formOf = (event: GoogleCalendarEvent): EventForm => {
  const start = event.start?.dateTime || event.start?.date;
  const end = event.end?.dateTime;
  const dayAfterEnd = event.end?.date;

  let endDate = "";
  if (dayAfterEnd)
    endDate = getEndOfDay(subDays(fromDateTimeLocalString(dayAfterEnd), 1));
  else if (end) endDate = isoToDateTimeLocal(end);

  return {
    summary: event.summary || "",
    description: event.description || "",
    startDate: start ? isoToDateTimeLocal(start) : "",
    endDate,
    isAllDay: !!event.start?.date,
  };
};

/** What an edit sends: only the fields it changed, and both dates when their kind changes. */
const buildUpdatePayload = (
  changed: Partial<EventForm>,
  form: EventForm,
  selectedEvent: GoogleCalendarEvent,
  selectedCalendarId: string,
): Record<string, unknown> => {
  const payload: Record<string, unknown> = {
    event_id: selectedEvent.id,
    calendar_id: selectedEvent.calendarId || selectedCalendarId || "primary",
  };

  const { summary, description, isAllDay } = changed;
  if (summary !== undefined) payload.summary = summary;
  if (description !== undefined) payload.description = description;
  if (isAllDay !== undefined) payload.is_all_day = isAllDay;

  const dates = resolveEventDates(
    form.isAllDay,
    isAllDay === undefined ? changed : form,
  );
  Object.assign(payload, dates);
  if (!form.isAllDay && (dates.start || dates.end)) {
    payload.timezone = getEventTimezone(selectedEvent);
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
  const unsavedDatesRef = useRef<Partial<EventDates>>({});

  const resetForm = useCallback(() => {
    unsavedDatesRef.current = {};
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
      unsavedDatesRef.current = {};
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
    async (changed: Partial<EventForm>) => {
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
          changed,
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
          saveEdit({ summary: value });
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
          saveEdit({ description: value });
        }, 1000);
      }
    },
    [isCreating, saveEdit],
  );

  const handleDateChange = useCallback(
    (field: "start" | "end", value: string) => {
      // The range picker changes both ends in one go, before this form renders again.
      const edited = unsavedDatesRef.current;
      if (field === "start") {
        setStartDate(value);
        edited.startDate = value;
      } else {
        setEndDate(value);
        edited.endDate = value;
      }

      if (dateTimeoutRef.current) {
        clearTimeout(dateTimeoutRef.current);
      }

      if (!isCreating) {
        dateTimeoutRef.current = setTimeout(() => {
          // Validate only when actually saving
          const dates = { startDate, endDate, ...edited };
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

          unsavedDatesRef.current = {};
          saveEdit(edited);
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
        saveEdit({ isAllDay: value });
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

        const createPayload = {
          summary,
          description,
          is_all_day: isAllDay,
          ...resolveEventDates(isAllDay, { startDate, endDate }),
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
        ...resolveEventDates(isAllDay, { startDate, endDate }),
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

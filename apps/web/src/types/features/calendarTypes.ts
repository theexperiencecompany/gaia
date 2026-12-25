import type {
  GoogleCalendarEventDateTime,
  GoogleCalendarEventResource,
  GoogleCalendarPerson,
} from "@shared/api/generated";

export interface BirthdayProperties {
  contact: string;
  type: "birthday";
}

/**
 * The API forwards Google's event resource verbatim and declares only the
 * fields it reads itself (`GoogleCalendarEventResource`); the rest of Google's
 * schema is what this interface describes. This is the one place that says so.
 */
export const asGoogleCalendarEvents = (
  events: GoogleCalendarEventResource[],
): GoogleCalendarEvent[] => events as unknown as GoogleCalendarEvent[];

export const asGoogleCalendarEvent = (
  event: GoogleCalendarEventResource,
): GoogleCalendarEvent => event as unknown as GoogleCalendarEvent;

export interface GoogleCalendarEvent {
  kind: string;
  etag: string;
  id: string;
  status: "confirmed" | "tentative" | "cancelled";
  htmlLink: string;
  created: string;
  updated: string;
  summary: string;
  description: string;
  location?: string;
  creator: GoogleCalendarPerson;
  organizer: GoogleCalendarPerson;
  start: GoogleCalendarEventDateTime;
  end: GoogleCalendarEventDateTime;
  recurrence?: string[];
  transparency?: "opaque" | "transparent";
  backgroundColor?: string;
  visibility?: "default" | "public" | "private";
  iCalUID: string;
  sequence: number;
  reminders?: {
    useDefault: boolean;
  };
  birthdayProperties?: BirthdayProperties;
  eventType?:
    | "default"
    | "birthday"
    | "outOfOffice"
    | "reminder"
    | "appointment"
    | "meeting"
    | "task"
    | "holiday"
    | "work"
    | "travel"
    | "sports"
    | "concert"
    | "party"
    | "health"
    | "study"
    | "wedding";
  calendarId?: string;
  calendarTitle?: string;
}

export type { CalendarOptions } from "@shared/chat";

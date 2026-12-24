/** Every calendar query key; a server calendar push invalidates the upcoming events. */
export const calendarKeys = {
  calendars: ["calendars"] as const,
  upcoming: ["upcoming-events"] as const,
};

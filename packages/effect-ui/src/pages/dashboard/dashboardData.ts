import { Query } from "@effect/ui";
import { Effect, Schema } from "effect";
import { ProjectList, Todo, TodoList } from "../../domain/Todo";
import { Api, ApiError } from "../../services/Api";
import { EmailSummary, GmailMessagesResponse } from "../mail/mailData";

/**
 * The dashboard's data. Every widget keeps the endpoint its React original
 * (useHomePage / GridSection) reads:
 *
 * - first steps: GET /user/first-steps
 * - unread emails: GET /gmail/search?is_read=false&max_results=10
 * - events: GET /calendar/events?max_results=50&start_date&end_date
 * - calendars: GET /calendar/list
 * - inbox todos: GET /todos?completed=false
 * - projects: GET /projects
 * - todo counts: GET /todos/counts
 * - workflows: GET /workflows
 * - user: GET /user/me
 * - integration states: GET /integrations/status + /integrations/me/snapshot
 *
 * Recent conversations are not fetched: the React card reads the local chat
 * database through `useConversationList`, so the branch hands the Effect page
 * the same rows as props.
 */

export const CurrentUser = Schema.Struct({
  user_id: Schema.String,
  name: Schema.optional(Schema.NullOr(Schema.String)),
  email: Schema.optional(Schema.NullOr(Schema.String)),
  picture: Schema.optional(Schema.NullOr(Schema.String)),
  timezone: Schema.optional(Schema.NullOr(Schema.String)),
});

export type CurrentUser = typeof CurrentUser.Type;

export const FirstStep = Schema.Struct({
  key: Schema.Literals([
    "say_hi",
    "connect_integration",
    "link_platform",
    "create_workflow",
  ]),
  done: Schema.Boolean,
});

export type FirstStep = typeof FirstStep.Type;

export const FirstSteps = Schema.Struct({
  steps: Schema.Array(FirstStep),
  collapsed: Schema.Boolean,
});

export type FirstSteps = typeof FirstSteps.Type;

export const TodoCounts = Schema.Struct({
  completed: Schema.Number,
  inbox: Schema.Number,
  overdue: Schema.Number,
  today: Schema.Number,
  upcoming: Schema.Number,
});

export type TodoCounts = typeof TodoCounts.Type;

export const Workflow = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  description: Schema.optional(Schema.NullOr(Schema.String)),
  activated: Schema.optional(Schema.Boolean),
  steps: Schema.optional(
    Schema.Array(Schema.Struct({ category: Schema.String })),
  ),
});

export type Workflow = typeof Workflow.Type;

export const CalendarEvent = Schema.Struct({
  id: Schema.String,
  summary: Schema.optional(Schema.NullOr(Schema.String)),
  calendarId: Schema.optional(Schema.NullOr(Schema.String)),
  start: Schema.Struct({
    date: Schema.optional(Schema.NullOr(Schema.String)),
    dateTime: Schema.optional(Schema.NullOr(Schema.String)),
  }),
  end: Schema.Struct({
    date: Schema.optional(Schema.NullOr(Schema.String)),
    dateTime: Schema.optional(Schema.NullOr(Schema.String)),
  }),
  organizer: Schema.optional(
    Schema.Struct({ email: Schema.optional(Schema.NullOr(Schema.String)) }),
  ),
  creator: Schema.optional(
    Schema.Struct({ email: Schema.optional(Schema.NullOr(Schema.String)) }),
  ),
});

export type CalendarEvent = typeof CalendarEvent.Type;

export const CalendarList = Schema.Struct({
  items: Schema.Array(
    Schema.Struct({
      id: Schema.String,
      summary: Schema.optional(Schema.NullOr(Schema.String)),
      backgroundColor: Schema.optional(Schema.NullOr(Schema.String)),
      primary: Schema.optional(Schema.Boolean),
    }),
  ),
});

export const CalendarItem = Schema.Struct({
  id: Schema.String,
  name: Schema.String,
  backgroundColor: Schema.optional(Schema.String),
});

export type CalendarItem = typeof CalendarItem.Type;

export const DashboardConversation = Schema.Struct({
  conversation_id: Schema.String,
  title: Schema.String,
  description: Schema.String,
  starred: Schema.Boolean,
  is_system_generated: Schema.Boolean,
  updated_at: Schema.String,
  messageCount: Schema.Number,
});

export type DashboardConversation = typeof DashboardConversation.Type;

/** `useIntegrations`'s merged snapshot + live status, narrowed to what the cards read. */
export const IntegrationStates = Schema.Struct({
  statuses: Schema.Record(Schema.String, Schema.Boolean),
  integrations: Schema.Array(
    Schema.Struct({
      id: Schema.String,
      status: Schema.String,
    }),
  ),
});

export type IntegrationStates = typeof IntegrationStates.Type;

export const integrationStatusQuery = Schema.Struct({
  statuses: Schema.Record(Schema.String, Schema.Boolean),
});

export const integrationSnapshotQuery = Schema.Struct({
  integrations: Schema.Array(
    Schema.Struct({
      id: Schema.String,
      status: Schema.String,
    }),
  ),
});

export const EventWindow = Schema.Struct({
  maxResults: Schema.Number,
  startDate: Schema.String,
  endDate: Schema.String,
});

export type EventWindow = typeof EventWindow.Type;

/** `useUpcomingEventsQuery`'s window: today through today + 30 days. */
export const eventWindow = (): EventWindow => {
  const today = new Date();
  const startDate = today.toISOString().slice(0, 10);
  const endDateObj = new Date(today);
  endDateObj.setDate(today.getDate() + 30);
  return {
    maxResults: 50,
    startDate,
    endDate: endDateObj.toISOString().slice(0, 10),
  };
};

export class GetCurrentUser extends Query.Service<GetCurrentUser>()(
  "Dashboard/GetCurrentUser",
  {
    success: CurrentUser,
    error: ApiError,
    staleTime: "Infinity",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/user/me", { method: "GET" }, CurrentUser);
    }),
  );
}

export class GetFirstSteps extends Query.Service<GetFirstSteps>()(
  "Dashboard/GetFirstSteps",
  {
    success: FirstSteps,
    error: ApiError,
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request("/user/first-steps", { method: "GET" }, FirstSteps);
    }),
  );
}

export class GetTodoCounts extends Query.Service<GetTodoCounts>()(
  "Dashboard/GetTodoCounts",
  {
    success: TodoCounts,
    error: ApiError,
    staleTime: "30 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/todos/counts", { method: "GET" }, TodoCounts);
    }),
  );
}

/** The card's list: `useTodoData({ filters: { completed: false } })`. */
export class ListInboxTodos extends Query.Service<ListInboxTodos>()(
  "Dashboard/ListInboxTodos",
  {
    success: Schema.Array(Todo),
    error: ApiError,
    staleTime: "30 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          // React's Inbox Todos reads the shared TodoStore, which the shell
          // refreshAll() also fills unfiltered; the widget renders that whole
          // list (completed rows included) and slices the first five.
          .request("/todos", { method: "GET" }, TodoList)
          .pipe(Effect.map((response) => response.data));
    }),
  );
}

export class ListDashboardProjects extends Query.Service<ListDashboardProjects>()(
  "Dashboard/ListProjects",
  {
    success: ProjectList,
    error: ApiError,
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/projects", { method: "GET" }, ProjectList);
    }),
  );
}

export class ListWorkflows extends Query.Service<ListWorkflows>()(
  "Dashboard/ListWorkflows",
  {
    success: Schema.Array(Workflow),
    error: ApiError,
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request(
            "/workflows",
            { method: "GET" },
            Schema.Struct({ workflows: Schema.Array(Workflow) }),
          )
          .pipe(Effect.map((response) => response.workflows));
    }),
  );
}

export class ListDashboardEvents extends Query.Service<ListDashboardEvents>()(
  "Dashboard/ListEvents",
  {
    args: EventWindow,
    success: Schema.Array(CalendarEvent),
    error: ApiError,
    staleTime: "5 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ maxResults, startDate, endDate }) =>
        api
          .request(
            `/calendar/events?max_results=${maxResults}&start_date=${startDate}&end_date=${endDate}`,
            { method: "GET" },
            Schema.Struct({ events: Schema.Array(CalendarEvent) }),
          )
          .pipe(Effect.map((response) => response.events));
    }),
  );
}

export class ListDashboardCalendars extends Query.Service<ListDashboardCalendars>()(
  "Dashboard/ListCalendars",
  {
    success: Schema.Array(CalendarItem),
    error: ApiError,
    staleTime: "10 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request("/calendar/list", { method: "GET" }, CalendarList).pipe(
          Effect.map((response) =>
            response.items.map((item) => ({
              id: item.id,
              name: item.summary ?? "",
              ...(item.backgroundColor !== null &&
              item.backgroundColor !== undefined
                ? { backgroundColor: item.backgroundColor }
                : {}),
            })),
          ),
        );
    }),
  );
}

export class ListUnreadEmails extends Query.Service<ListUnreadEmails>()(
  "Dashboard/ListUnreadEmails",
  {
    success: Schema.Array(EmailSummary),
    error: ApiError,
    staleTime: "5 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request(
            "/gmail/search?is_read=false&max_results=10",
            { method: "GET" },
            GmailMessagesResponse,
          )
          .pipe(Effect.map((response) => response.messages));
    }),
  );
}

export class GetIntegrationStates extends Query.Service<GetIntegrationStates>()(
  "Dashboard/GetIntegrationStates",
  {
    success: IntegrationStates,
    error: ApiError,
    staleTime: "30 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        Effect.all(
          [
            api.request(
              "/integrations/status",
              { method: "GET" },
              integrationStatusQuery,
            ),
            api.request(
              "/integrations/me/snapshot",
              { method: "GET" },
              integrationSnapshotQuery,
            ),
          ],
          { concurrency: "unbounded" },
        ).pipe(
          Effect.map(([statuses, snapshot]) => ({
            statuses: statuses.statuses,
            integrations: snapshot.integrations,
          })),
        );
    }),
  );
}

export type IntegrationState =
  | "connected"
  | "pending"
  | "expired"
  | "disconnected";

export const CONNECT_ACTION_LABEL: Record<IntegrationState, string> = {
  connected: "Connected",
  pending: "Retry",
  expired: "Reconnect",
  disconnected: "Connect",
};

/**
 * `useIntegrations().getIntegrationStatus(id)` followed by
 * `integrationConnectionState`. The live status map only ever upgrades a
 * snapshot to connected; an expired grant keeps its snapshot status.
 */
export const integrationState = (
  data: IntegrationStates | undefined,
  integrationId: string,
): IntegrationState => {
  if (data === undefined) return "disconnected";
  const item = data.integrations.find(
    (integration) => integration.id.toLowerCase() === integrationId,
  );
  if (item === undefined) return "disconnected";
  const live =
    data.statuses[item.id] ??
    data.statuses[item.id.toLowerCase()] ??
    data.statuses[integrationId];
  const status =
    live === true && item.status !== "connected" ? "connected" : item.status;
  switch (status) {
    case "connected":
      return "connected";
    case "created":
      return "pending";
    case "expired":
      return "expired";
    default:
      return "disconnected";
  }
};

// ---------------------------------------------------------------------------
// Date formatting
// ---------------------------------------------------------------------------

/** `getSimpleTimeGreeting` from `@shared/utils`. */
export const simpleTimeGreeting = (): string => {
  const hour = new Date().getHours();
  if (hour >= 5 && hour < 12) return "Good morning";
  if (hour >= 12 && hour < 17) return "Good afternoon";
  if (hour >= 17 && hour < 21) return "Good evening";
  return "Good night";
};

/** `formatDate` from apps/web/src/utils/date/dateUtils.ts. */
export const formatDate = (dateString: string): string => {
  const date = new Date(dateString);
  const today = new Date();
  const tomorrow = new Date(today);
  tomorrow.setDate(today.getDate() + 1);

  if (date.toDateString() === today.toDateString()) return "Today";
  if (date.toDateString() === tomorrow.toDateString()) return "Tomorrow";
  return date.toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
  });
};

export const isToday = (dueDate: string, completed: boolean): boolean => {
  if (completed) return false;
  const d = new Date(dueDate);
  const now = new Date();
  return (
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate()
  );
};

export const isOverdue = (dueDate: string, completed: boolean): boolean =>
  new Date(dueDate) < new Date() && !completed;

export const browserTimezone = (): string => {
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (zone !== undefined && zone !== "") {
      new Intl.DateTimeFormat("en-US", { timeZone: zone });
      return zone;
    }
  } catch {
    // Fall through to UTC, as the web helper does off the main thread.
  }
  return "UTC";
};

const scheduledLabelFormatters = new Map<string, Intl.DateTimeFormat>();

export const scheduledLabel = (
  scheduledAt: string,
  timezone: string | undefined,
): string => {
  const zone =
    timezone !== undefined && timezone.trim() !== ""
      ? timezone
      : browserTimezone();
  let formatter = scheduledLabelFormatters.get(zone);
  if (formatter === undefined) {
    formatter = new Intl.DateTimeFormat("en-US", {
      weekday: "short",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      hour12: true,
      timeZone: zone,
    });
    scheduledLabelFormatters.set(zone, formatter);
  }
  return formatter.format(new Date(scheduledAt));
};

// `formatDistanceToNow(date, { addSuffix: true })` from date-fns, whose output
// the React chip shows. Ported because the package has no date-fns dependency.
const MINUTES_IN_DAY = 1440;
const MINUTES_IN_MONTH = 43200;
const MINUTES_IN_ALMOST_TWO_DAYS = 2520;

const lastDayOfMonth = (date: Date): boolean => {
  const day = date.getDate();
  return day === new Date(date.getFullYear(), date.getMonth() + 1, 0).getDate();
};

const differenceInCalendarMonths = (later: Date, earlier: Date): number =>
  (later.getFullYear() - earlier.getFullYear()) * 12 +
  (later.getMonth() - earlier.getMonth());

const differenceInMonths = (laterDate: Date, earlierDate: Date): number => {
  const sign = laterDate.getTime() >= earlierDate.getTime() ? 1 : -1;
  const workingLater = new Date(laterDate.getTime());
  const earlier = new Date(earlierDate.getTime());
  const difference = Math.abs(
    differenceInCalendarMonths(workingLater, earlier),
  );

  if (difference < 1) return 0;

  if (workingLater.getMonth() === 1 && workingLater.getDate() > 27) {
    workingLater.setDate(30);
  }

  workingLater.setMonth(workingLater.getMonth() - sign * difference);

  let isLastMonthNotFull =
    (workingLater.getTime() >= earlier.getTime() ? 1 : -1) === -sign;

  if (
    lastDayOfMonth(laterDate) &&
    difference === 1 &&
    laterDate.getTime() >= earlier.getTime()
  ) {
    isLastMonthNotFull = false;
  }

  const result = sign * (difference - Number(isLastMonthNotFull));
  return result === 0 ? 0 : result;
};

const shortDistance = (minutes: number): string | null => {
  if (minutes < 2) {
    return minutes === 0 ? "less than a minute" : `${minutes} minutes`;
  }
  if (minutes < 45) return `${minutes} minutes`;
  if (minutes < 90) return "about 1 hour";
  if (minutes < MINUTES_IN_DAY) {
    const hours = Math.round(minutes / 60);
    return hours === 1 ? "about 1 hour" : `about ${hours} hours`;
  }
  if (minutes < MINUTES_IN_ALMOST_TWO_DAYS) return "1 day";
  if (minutes < MINUTES_IN_MONTH) {
    const days = Math.round(minutes / MINUTES_IN_DAY);
    return days === 1 ? "1 day" : `${days} days`;
  }
  if (minutes < MINUTES_IN_MONTH * 2) {
    const months = Math.round(minutes / MINUTES_IN_MONTH);
    return months === 1 ? "about 1 month" : `about ${months} months`;
  }
  return null;
};

const monthDistance = (minutes: number, months: number): string => {
  if (months < 12) {
    const nearest = Math.round(minutes / MINUTES_IN_MONTH);
    return nearest === 1 ? "1 month" : `${nearest} months`;
  }

  const monthsSinceStartOfYear = months % 12;
  const years = Math.trunc(months / 12);

  if (monthsSinceStartOfYear < 3) {
    return years === 1 ? "about 1 year" : `about ${years} years`;
  }
  if (monthsSinceStartOfYear < 9) {
    return years === 1 ? "over 1 year" : `over ${years} years`;
  }
  const next = years + 1;
  return next === 1 ? "almost 1 year" : `almost ${next} years`;
};

const formatDistance = (date: Date, baseDate: Date): string => {
  const comparison = date.getTime() >= baseDate.getTime() ? 1 : -1;
  const later = comparison > 0 ? date : baseDate;
  const earlier = comparison > 0 ? baseDate : date;

  const seconds = Math.trunc((later.getTime() - earlier.getTime()) / 1000);
  const minutes = Math.round(seconds / 60);

  const distance =
    shortDistance(minutes) ??
    monthDistance(minutes, differenceInMonths(later, earlier));

  return comparison > 0 ? `in ${distance}` : `${distance} ago`;
};

/** The expiry chip's text, computed at render as the React chip does. */
export const expiresLabel = (expiresAt: string): string =>
  formatDistance(new Date(expiresAt), new Date());

/** `formatTime` from UpcomingEventsView. */
export const eventTime = (startTime: string, endTime: string): string => {
  const start = new Date(startTime);
  const end = new Date(endTime);

  const formatTimeString = (date: Date) => {
    const hours = date.getHours();
    const minutes = date.getMinutes();
    const ampm = hours >= 12 ? "PM" : "AM";
    const hour12 = hours % 12 || 12;
    const minuteStr = minutes.toString().padStart(2, "0");
    if (minutes === 0) return `${hour12} ${ampm}`;
    return `${hour12}:${minuteStr} ${ampm}`;
  };

  const startStr = formatTimeString(start);
  const endStr = formatTimeString(end);

  if (start.getHours() < 12 && end.getHours() >= 12) {
    return `${startStr} to ${endStr}`;
  }
  if (start.getHours() >= 12 && end.getHours() >= 12) {
    return `${startStr.replace(" PM", "")} to ${endStr}`;
  }
  if (start.getHours() < 12 && end.getHours() < 12) {
    return `${startStr.replace(" AM", "")} to ${endStr}`;
  }
  return `${startStr} to ${endStr}`;
};

export const isEventPassed = (event: CalendarEvent): boolean => {
  const now = new Date();
  if (event.start.date !== null && event.start.date !== undefined) {
    if (event.start.dateTime === null || event.start.dateTime === undefined) {
      const eventDate = new Date(event.start.date);
      eventDate.setHours(23, 59, 59, 999);
      return now > eventDate;
    }
  }
  if (event.end.dateTime !== null && event.end.dateTime !== undefined) {
    return now > new Date(event.end.dateTime);
  }
  return false;
};

/**
 * `getEventColor` from `features/calendar/utils/eventColors.ts`: calendar id,
 * then organizer email, then creator email, then GAIA blue.
 */
export const eventColor = (
  event: CalendarEvent,
  calendars: readonly CalendarItem[],
): string => {
  const byId = new Map(calendars.map((calendar) => [calendar.id, calendar]));
  const calendarId = event.calendarId;
  if (calendarId !== null && calendarId !== undefined) {
    const calendar = byId.get(calendarId);
    if (calendar?.backgroundColor !== undefined)
      return calendar.backgroundColor;
  }
  const organizer = event.organizer?.email;
  if (organizer !== null && organizer !== undefined) {
    const calendar = byId.get(organizer);
    if (calendar?.backgroundColor !== undefined)
      return calendar.backgroundColor;
  }
  const creator = event.creator?.email;
  if (creator !== null && creator !== undefined) {
    const calendar = byId.get(creator);
    if (calendar?.backgroundColor !== undefined)
      return calendar.backgroundColor;
  }
  return "#00bbff";
};

/** `extractSenderName` from EmailListCard. */
export const extractSenderName = (from: string): string => {
  const match = from.match(/^"?([^"<]+)"?\s*</);
  if (match) return match[1].trim();

  const spaceMatch = from.match(/^([^<]+)\s+</);
  if (spaceMatch) return spaceMatch[1].trim();

  const emailMatch = from.match(/<([^>]+)>/);
  if (emailMatch) return emailMatch[1].split("@")[0];

  return from.split("@")[0] || from;
};

/** `formatTime` from EmailListCard. */
export const emailTime = (time: string): string => {
  if (time === "") return "Yesterday";

  const date = new Date(time);
  const now = new Date();
  const diffInHours = (now.getTime() - date.getTime()) / (1000 * 60 * 60);

  if (diffInHours < 24) {
    return date.toLocaleTimeString("en-US", {
      hour: "numeric",
      minute: "2-digit",
      hour12: true,
    });
  }
  if (diffInHours < 48) return "Yesterday";
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
};

import type { View } from "@effect/ui";
import { Command, Component, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { type Project, Todo } from "../../domain/Todo";
import { Api } from "../../services/Api";
import {
  browserTimezone,
  type CalendarEvent,
  type CalendarItem,
  CONNECT_ACTION_LABEL,
  type DashboardConversation,
  emailTime,
  eventColor,
  eventTime,
  eventWindow,
  expiresLabel,
  extractSenderName,
  formatDate,
  GetCurrentUser,
  GetFirstSteps,
  GetIntegrationStates,
  GetTodoCounts,
  integrationState,
  isEventPassed,
  isOverdue,
  isToday,
  ListDashboardCalendars,
  ListDashboardEvents,
  ListDashboardProjects,
  ListInboxTodos,
  ListUnreadEmails,
  ListWorkflows,
  scheduledLabel,
  simpleTimeGreeting,
  type Workflow,
} from "./dashboardData";
import {
  CATEGORY_ALIASES,
  CATEGORY_ICONS,
  CHEVRON_RIGHT_PATH,
  DISCORD_PATH,
  GLYPHS,
  GMAIL_PATHS,
  GOOGLE_CALENDAR_PATHS,
} from "./icons";

export type { DashboardConversation } from "./dashboardData";

/**
 * The /dashboard route, ported 1:1 from
 * apps/web/src/app/[locale]/(main)/dashboard/page.tsx,
 * features/chat/components/interface/sections/GridSection.tsx and its six
 * widgets: FirstStepsCard, UnreadEmailsView, UpcomingEventsView,
 * InboxTodosView, WorkflowListView and RecentConversationsView, plus the
 * inert DummyComposer.
 *
 * Each widget keeps its own query and its own loading, empty and connect
 * state. The card shell is BaseCardView, copied class for class.
 *
 * Not ported: the "Ask GAIA" dropdown menus behind their closed trigger (the
 * trigger itself is drawn), the TodoSidebar that opens from a todo row, the
 * OAuth connect flow, and the action prompts an email or event row appends to
 * the composer. Recent conversations is local IndexedDB data in React, so the
 * branch passes those rows as props instead of inventing an endpoint.
 */

const DASHBOARD_CONVERSATIONS = Schema.Array(
  Schema.Struct({
    conversation_id: Schema.String,
    title: Schema.String,
    description: Schema.String,
    starred: Schema.Boolean,
    is_system_generated: Schema.Boolean,
    updated_at: Schema.String,
    messageCount: Schema.Number,
  }),
);

export const DashboardMessage = UiSchema.TaggedEnum({
  RequestedToggle: { id: Schema.String, completed: Schema.Boolean },
  ToggledTodo: {},
  FailedToggle: { message: Schema.String },
  Opened: {},
});

type DashboardH = H<typeof DashboardMessage.Type>;

export class ToggleInboxTodo extends Command.Service<ToggleInboxTodo>()(
  "Dashboard/ToggleInboxTodo",
  {
    args: { id: Schema.String, completed: Schema.Boolean },
    success: DashboardMessage,
    invalidates: () => [ListInboxTodos, GetTodoCounts],
    optimistic: ({ id, completed }) => [
      ListInboxTodos.patchAll((todos) =>
        todos.map((todo) => (todo.id === id ? { ...todo, completed } : todo)),
      ),
    ],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ id, completed }) =>
        api
          .request(
            `/todos/${encodeURIComponent(id)}`,
            { method: "PUT", body: JSON.stringify({ completed }) },
            Todo,
          )
          .pipe(
            Effect.match({
              onSuccess: () => DashboardMessage.ToggledTodo(),
              onFailure: (error) =>
                DashboardMessage.FailedToggle({ message: error.message }),
            }),
          );
    }),
  );
}

// ---------------------------------------------------------------------------
// Shared class strings
// ---------------------------------------------------------------------------

/**
 * HeroUI Chip size="sm" radius="sm" variant="flat". The class strings are the
 * merged output of the chip theme and each caller's className, so the DOM
 * keeps the chip's own classes exactly.
 */
const CHIP_BASE =
  "relative max-w-fit min-w-min justify-between box-border whitespace-nowrap h-6 text-tiny rounded-small";
const CHIP_DEFAULT = `${CHIP_BASE} bg-default/40 flex items-center text-zinc-400 px-1`;
const CHIP_SUCCESS = `${CHIP_BASE} bg-success/20 dark:text-success flex items-center text-zinc-400 px-1`;
const CHIP_DANGER = `${CHIP_BASE} bg-danger/20 dark:text-danger-500 flex items-center text-zinc-400 px-1`;
const CHIP_PRIMARY = `${CHIP_BASE} bg-primary/20 flex items-center text-zinc-400 px-1`;
const CHIP_WARNING = `${CHIP_BASE} bg-warning/20 dark:text-warning flex items-center text-zinc-400 px-1`;
const CHIP_TRACKED = `${CHIP_BASE} bg-primary/20 flex items-center text-primary px-1`;
const CHIP_PLAIN = `${CHIP_BASE} bg-default/40 inline-flex items-center text-zinc-400 px-1`;
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-1 pl-0.5";
const CHIP_ICON = "max-h-[80%] mx-1";

const PRIORITY_CHIP: Record<Todo["priority"], string | null> = {
  high: "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap h-6 text-tiny rounded-small px-2 text-red-400 bg-red-400/10",
  medium:
    "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap h-6 text-tiny rounded-small px-2 text-yellow-400 bg-yellow-400/10",
  low: "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap h-6 text-tiny rounded-small px-2 text-blue-400 bg-blue-400/10",
  none: null,
};

const CHECKBOX_BASE =
  "relative inline-flex items-center justify-center shrink-0 overflow-hidden before:content-[''] before:absolute before:inset-0 before:border-solid before:border-2 before:box-border before:border-default after:content-[''] after:absolute after:inset-0 after:scale-50 after:opacity-0 after:origin-center group-data-[selected=true]:after:scale-100 group-data-[selected=true]:after:opacity-100 group-data-[hover=true]:before:bg-default-100 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background w-5 h-5 me-2 rounded-full before:rounded-full after:rounded-full before:transition-colors group-data-[pressed=true]:scale-95 transition-transform after:transition-transform-opacity after:!ease-linear after:!duration-200 motion-reduce:transition-none";

/** `useTodoItem`'s `color` prop: the checked fill follows the todo's priority. */
const CHECKBOX_COLOR: Record<Todo["priority"], string> = {
  high: "after:bg-danger after:text-danger-foreground text-danger-foreground",
  medium:
    "after:bg-warning after:text-warning-foreground text-warning-foreground",
  low: "after:bg-primary after:text-primary-foreground text-primary-foreground",
  none: "after:bg-default after:text-default-foreground text-default-foreground",
};

const PRIORITY_RING: Record<Todo["priority"], string> = {
  high: "border-red-500",
  medium: "border-yellow-500",
  low: "border-blue-500",
  none: "border-zinc-500",
};

// HeroUI Button's shared base and the sizes used on the page.
const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 transition-transform-colors-opacity motion-reduce:transition-none";
const ASK_GAIA_BUTTON = `${BUTTON_BASE} text-tiny gap-2 rounded-small px-3 min-w-16 h-8 bg-default/40 text-zinc-400 text-xs [&>svg]:max-w-[theme(spacing.8)]`;
const REFRESH_BUTTON = `${BUTTON_BASE} text-tiny gap-2 rounded-small px-0 !gap-0 min-w-8 w-8 h-8 bg-transparent data-[hover=true]:bg-default/40 min-w-0 text-zinc-400 transition-colors duration-200 hover:bg-zinc-800`;
const CONNECT_BUTTON = `${BUTTON_BASE} px-4 min-w-20 h-10 text-small gap-2 rounded-medium bg-primary text-primary-foreground mt-2 px-4`;

// HeroUI Skeleton (`@heroui/theme` skeleton()), as `Skeleton` renders it.
const SKELETON_BASE =
  "group relative overflow-hidden bg-content3 dark:bg-content2 pointer-events-none before:opacity-100 before:absolute before:inset-0 before:-translate-x-full before:border-t before:border-content4/30 before:bg-gradient-to-r before:from-transparent before:via-content4 dark:before:via-default-700/10 before:to-transparent after:opacity-100 after:absolute after:inset-0 after:-z-10 after:bg-content3 dark:after:bg-content2 data-[loaded=true]:pointer-events-auto data-[loaded=true]:overflow-visible data-[loaded=true]:!bg-transparent data-[loaded=true]:before:opacity-0 data-[loaded=true]:before:-z-10 data-[loaded=true]:before:animate-none data-[loaded=true]:after:opacity-0 before:animate-shimmer transition-background !duration-300";
const SKELETON_CONTENT =
  "opacity-0 group-data-[loaded=true]:opacity-100 transition-opacity motion-reduce:transition-none !duration-300";

// shadcn `Button` from the demo composer, with its size/variant overrides
// merged in (tailwind-merge drops the conflicting defaults).
const SHADCN_BUTTON =
  "inline-flex items-center active:scale-95 transition-all! duration-300 justify-center gap-2 whitespace-nowrap text-sm font-medium disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive cursor-pointer";
const SHADCN_ICON_BUTTON = `${SHADCN_BUTTON} size-9`;

// ---------------------------------------------------------------------------
// Small building blocks
// ---------------------------------------------------------------------------

const glyph = (
  h: DashboardH,
  name: string,
  className?: string,
  width = 24,
  height = 24,
) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(width))
    .attr("height", String(height))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class(className)
    .children(
      (GLYPHS[name] ?? GLYPHS.Tools ?? []).map((path) =>
        h.path
          .attr("d", path.d)
          .attr("fill", "currentColor")
          .attr("fill-rule", path.fillRule),
      ),
    );

const brandIcon = (
  h: DashboardH,
  paths: readonly { readonly d: string; readonly fill: string }[],
  width: number,
  height: number,
  viewBox: string,
) =>
  h.svg
    .attr("fill", "transparent")
    .attr("height", String(height))
    .attr("width", String(width))
    .attr("viewBox", viewBox)
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .children(
      paths.map((path) => h.path.attr("d", path.d).attr("fill", path.fill)),
    );

const discordIcon = (h: DashboardH, width: number, height: number) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(width))
    .attr("height", String(height))
    .attr("fill", "currentColor")
    .attr("color", "#5865f2")
    .attr("viewBox", "0 0 16 16")
    .children(h.path.attr("d", DISCORD_PATH));

const chevronRight = (h: DashboardH) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "20")
    .attr("height", "20")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "none")
    .attr("stroke", "currentColor")
    .attr("stroke-width", "2")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class("text-zinc-400")
    .children(h.path.attr("d", CHEVRON_RIGHT_PATH));

const checkIcon = (h: DashboardH) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("role", "presentation")
    .attr("stroke", "currentColor")
    .attr("stroke-dasharray", "22")
    .attr("stroke-dashoffset", "66")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "2")
    .attr("viewBox", "0 0 17 18")
    .class(
      "z-10 opacity-0 group-data-[selected=true]:opacity-100 pointer-events-none w-4 h-3 transition-opacity motion-reduce:transition-none",
    )
    .children(h.polyline.attr("points", "1 9 7 14 15 4"));

const chip = (
  h: DashboardH,
  className: string,
  icon: View.Content<typeof DashboardMessage.Type, never> | null,
  label: string,
  color?: string | undefined,
) =>
  h.div
    .class(className)
    .style({ color })
    .children(icon, h.span.class(CHIP_CONTENT).children(label));

const capitalize = (value: string) =>
  value.charAt(0).toUpperCase() + value.slice(1);

const emptyIcon = (h: DashboardH, name: string) =>
  h.div
    .class("mb-2 opacity-50")
    .children(glyph(h, name, "h-6 w-6 text-zinc-500"));

/** HeroUI Spinner size="md" color="default". */
const spinnerMd = (h: DashboardH) =>
  h.div
    .attr("aria-label", "Loading")
    .class("relative inline-flex flex-col gap-2 items-center justify-center")
    .children(
      h.div
        .class("relative flex w-8 h-8")
        .children(
          h.i.class(
            "absolute w-full h-full rounded-full border-3 border-b-default animate-spinner-ease-spin border-solid border-t-transparent border-l-transparent border-r-transparent",
          ),
          h.i.class(
            "absolute w-full h-full rounded-full border-3 border-b-default opacity-75 animate-spinner-linear-spin border-dotted border-t-transparent border-l-transparent border-r-transparent",
          ),
        ),
    );

const avatar = (h: DashboardH, picture: string, name: string) =>
  h.span
    .attr("tabindex", "-1")
    .attr("data-hover", "false")
    .attr("data-focus", "false")
    .attr("data-focus-visible", "false")
    .class(
      "flex relative justify-center items-center box-border overflow-hidden align-middle text-white z-0 w-8 h-8 text-tiny bg-default text-default-foreground rounded-full shrink-0 ml-1 hover:scale-120 rotate-6 transition",
    )
    .children(
      h.img
        .attr("src", picture)
        .attr("alt", name)
        .attr("data-loaded", "true")
        .class(
          "flex object-cover w-full h-full transition-opacity !duration-500 opacity-0 data-[loaded=true]:opacity-100",
        ),
    );

// ---------------------------------------------------------------------------
// CardAction trigger (the dropdown contents are not ported)
// ---------------------------------------------------------------------------

const askGaiaButton = (h: DashboardH) =>
  h.button
    .attr("type", "button")
    .class(ASK_GAIA_BUTTON)
    .children(
      "Ask GAIA",
      h.svg
        .attr("xmlns", "http://www.w3.org/2000/svg")
        .attr("width", "24")
        .attr("height", "24")
        .attr("viewBox", "0 0 24 24")
        .attr("fill", "currentColor")
        .attr("stroke", "none")
        .attr("stroke-width", "0")
        .class("h-3.5 w-3.5")
        .children(
          ...(GLYPHS.ArrowUpRight01 ?? []).map((path) =>
            h.path
              .attr("d", path.d)
              .attr("fill", "currentColor")
              .attr("fill-rule", path.fillRule),
          ),
        ),
    );

// ---------------------------------------------------------------------------
// BaseCardView
// ---------------------------------------------------------------------------

interface ConnectState {
  readonly title: string;
  readonly description: string;
  readonly button: string;
  readonly icon: "gmail" | "calendar" | string;
}

interface BaseCardOptions {
  readonly title: string;
  readonly icon: string;
  readonly isFetching?: boolean;
  readonly isEmpty?: boolean;
  readonly emptyMessage?: string;
  readonly isConnected?: boolean;
  readonly connect?: ConnectState;
  readonly onRefresh?: boolean;
  readonly hasMenu?: boolean;
  readonly children: View.Input<typeof DashboardMessage.Type, never>;
}

const connectIcon = (h: DashboardH, icon: string) => {
  if (icon === "gmail") {
    return brandIcon(h, GMAIL_PATHS, 32, 32, "0 0 256 193");
  }
  if (icon === "calendar") {
    return brandIcon(h, GOOGLE_CALENDAR_PATHS, 32, 32, "0 0 256 256");
  }
  return glyph(h, icon, "h-6 w-6 text-zinc-500");
};

/** HeroUI `IntegrationConnectCard` with its default (non-outlined) frame. */
const IntegrationConnectCard = (h: DashboardH, state: ConnectState) =>
  h.div
    .class("flex flex-col items-center justify-center gap-1 ")
    .children(
      h.div.class("mb-2").children(connectIcon(h, state.icon)),
      h.div
        .class("text-center")
        .children(
          h.p.class("font-medium text-foreground").children(state.title),
          h.p
            .class("text-sm text-sm text-foreground-400")
            .children(state.description),
        ),
      h.button
        .attr("type", "button")
        .class(CONNECT_BUTTON)
        .children(state.button),
    );

const BaseCard = (h: DashboardH, options: BaseCardOptions) => {
  const connected = options.isConnected ?? true;

  const body =
    !connected && options.connect !== undefined
      ? h.div
          .class("flex h-full flex-col items-center justify-center p-6")
          .children(IntegrationConnectCard(h, options.connect))
      : options.isEmpty === true
        ? h.div
            .class("flex h-full flex-col items-center justify-center")
            .children(
              emptyIcon(h, options.icon),
              h.p
                .class("text-sm text-foreground/60")
                .children(options.emptyMessage ?? "No data available"),
            )
        : options.children;

  return h.div.class("flex h-full w-full flex-col rounded-3xl").children(
    h.div
      .class("flex flex-shrink-0 items-center justify-between px-4 py-3")
      .children(
        h.div.class("flex items-center gap-2").children(
          glyph(h, options.icon, "h-6 w-6 text-zinc-500"),
          h.h2.class("font-medium text-zinc-300").children(options.title),
          options.onRefresh === true && connected
            ? h.button
                .attr("type", "button")
                .class(REFRESH_BUTTON)
                .children(
                  h.div
                    .class("transition-transform duration-500 hover:rotate-180")
                    .children(glyph(h, "Redo", "h-4 w-4")),
                )
            : null,
        ),
        options.hasMenu === true ? askGaiaButton(h) : null,
      ),
    h.div
      .class("h-full flex-1 px-4 pb-4")
      .children(
        h.div
          .class(
            "h-full max-h-[40vh] min-h-[40vh] w-full overflow-y-auto rounded-2xl bg-secondary-bg",
          )
          .children(body),
      ),
  );
};

// ---------------------------------------------------------------------------
// First steps
// ---------------------------------------------------------------------------

const FIRST_STEP_DEFINITIONS = {
  say_hi: {
    label: "Say hi",
    description: "See what GAIA can do for you",
    icon: "BubbleChat",
  },
  connect_integration: {
    label: "Connect an integration",
    description: "Add Gmail, Calendar or Notion",
    icon: "Puzzle",
  },
  link_platform: {
    label: "Link a messaging app",
    description: "Chat from WhatsApp or Slack",
    icon: "SmartPhone01",
  },
  create_workflow: {
    label: "Create a workflow",
    description: "Put a weekly chore on autopilot",
    icon: "WorkflowSquare05",
  },
} as const;

const FIRST_STEP_HREF: Record<string, string> = {
  say_hi: "/c",
  connect_integration: "/integrations",
  link_platform: "/settings/linked-accounts",
  create_workflow: "/workflows",
};

const FirstStepRow = (
  h: DashboardH,
  step: { readonly key: string; readonly done: boolean },
) => {
  const definition =
    FIRST_STEP_DEFINITIONS[step.key as keyof typeof FIRST_STEP_DEFINITIONS] ??
    FIRST_STEP_DEFINITIONS.say_hi;
  const iconName = step.done ? "CheckmarkCircle02" : definition.icon;

  return h.button
    .key(step.key)
    .attr("type", "button")
    .class(
      "flex w-full min-w-0 cursor-pointer items-start gap-2.5 rounded-3xl bg-zinc-800/50 p-3 text-left transition-colors duration-200 hover:bg-zinc-700/50 focus-visible:bg-white/5 focus-visible:outline-none active:scale-[0.99]",
    )
    .on("click", () => {
      const href = FIRST_STEP_HREF[step.key];
      if (href !== undefined && typeof window !== "undefined") {
        window.location.assign(href);
      }
      return DashboardMessage.Opened();
    })
    .children(
      glyph(
        h,
        iconName,
        `mt-0.5 size-4 shrink-0 ${
          step.done ? "text-success" : "text-zinc-400"
        }`,
      ),
      h.span
        .class("flex min-w-0 flex-col")
        .children(
          h.span
            .class(
              `truncate text-sm font-medium ${
                step.done ? "text-zinc-400" : "text-zinc-200"
              }`,
            )
            .children(definition.label),
          h.span
            .class("truncate text-xs text-zinc-500")
            .children(definition.description),
        ),
    );
};

const FirstStepsCard = (
  h: DashboardH,
  steps: readonly { readonly key: string; readonly done: boolean }[],
): View.Content<typeof DashboardMessage.Type, never> | null => {
  if (!steps.some((step) => !step.done)) return null;

  return BaseCard(h, {
    title: "First steps",
    icon: "Rocket01",
    children: h.div
      .class("space-y-2 p-4")
      .children(steps.map((step) => FirstStepRow(h, step))),
  });
};

// ---------------------------------------------------------------------------
// Unread emails
// ---------------------------------------------------------------------------

interface EmailRow {
  readonly id: string;
  readonly from: string;
  readonly subject: string;
  readonly time: string;
  readonly threadId?: string | undefined;
}

const UnreadEmailsCard = (
  h: DashboardH,
  emails: readonly EmailRow[],
  state: ReturnType<typeof integrationState>,
  isFetching: boolean,
) => {
  const isConnected = state === "connected";
  const connectLabel = CONNECT_ACTION_LABEL[state];

  const formatted = emails
    .map((email) => ({
      from: email.from || "",
      subject: email.subject || "No Subject",
      time: email.time || "",
      thread_id: email.threadId,
      id: email.id,
    }))
    .sort((a, b) => {
      const timeA = new Date(a.time || 0).getTime();
      const timeB = new Date(b.time || 0).getTime();
      return timeB - timeA;
    });

  const isEmpty = !isFetching && formatted.length === 0;
  const single = formatted.length === 1;

  return BaseCard(h, {
    title: "Unread emails",
    icon: "InboxUnread",
    isFetching,
    isEmpty,
    emptyMessage: "No unread emails",
    isConnected,
    connect: {
      icon: "gmail",
      title: `${connectLabel} Your Gmail`,
      description: "Access and manage your emails",
      button: connectLabel,
    },
    hasMenu: true,
    children: isFetching
      ? h.div
          .class("flex h-full items-center justify-center")
          .children(spinnerMd(h))
      : h.div.class("w-full").children(
          h.div
            .class(
              `w-full max-w-2xl bg-secondary-bg px-3 text-white ${
                single ? "rounded-2xl py-1" : "rounded-3xl py-3"
              }`,
            )
            .children(
              h.div.class("overflow-y-auto divide-y divide-zinc-800").children(
                formatted.map((email) =>
                  h.button
                    .key(email.id)
                    .attr("type", "button")
                    .class(
                      "group flex w-full cursor-pointer items-center gap-4 p-3 text-left transition-colors hover:bg-zinc-700",
                    )
                    .children(
                      h.div
                        .class("w-40 flex-shrink-0")
                        .children(
                          h.span
                            .class(
                              "block truncate text-sm font-medium text-gray-300",
                            )
                            .children(
                              extractSenderName(email.from || "Unknown Sender"),
                            ),
                        ),
                      h.div
                        .class("min-w-0 flex-1")
                        .children(
                          h.span
                            .class(
                              "block truncate text-sm text-white group-hover:text-gray-100",
                            )
                            .children(email.subject || "Unknown Subject"),
                        ),
                      h.div
                        .class("w-20 flex-shrink-0 text-right")
                        .children(
                          h.span
                            .class("text-xs text-gray-400")
                            .children(emailTime(email.time || "")),
                        ),
                    ),
                ),
              ),
            ),
        ),
  });
};

// ---------------------------------------------------------------------------
// Upcoming events
// ---------------------------------------------------------------------------

const UpcomingEventsCard = (
  h: DashboardH,
  events: readonly CalendarEvent[],
  calendars: readonly CalendarItem[],
  state: ReturnType<typeof integrationState>,
) => {
  const isConnected = state === "connected";
  const connectLabel = CONNECT_ACTION_LABEL[state];

  const eventsByDay: Record<string, CalendarEvent[]> = {};
  for (const event of events) {
    let eventDate: string;
    if (event.start.date !== null && event.start.date !== undefined) {
      eventDate = event.start.date;
    } else if (
      event.start.dateTime !== null &&
      event.start.dateTime !== undefined
    ) {
      eventDate = new Date(event.start.dateTime).toISOString().slice(0, 10);
    } else {
      continue;
    }
    if (!eventsByDay[eventDate]) eventsByDay[eventDate] = [];
    eventsByDay[eventDate].push(event);
  }
  const getSortDate = (event: CalendarEvent) =>
    new Date(event.start.dateTime ?? event.start.date ?? "").getTime();
  for (const day of Object.values(eventsByDay)) {
    day.sort((a, b) => getSortDate(a) - getSortDate(b));
  }

  const hasEvents = Object.keys(eventsByDay).length > 0;

  return BaseCard(h, {
    title: "Upcoming events",
    icon: "CalendarUpload01",
    isEmpty: !hasEvents,
    emptyMessage: "No upcoming events",
    isConnected,
    connect: {
      icon: "calendar",
      title: `${connectLabel} Your Calendar`,
      description: "Manage events and view your schedule",
      button: connectLabel,
    },
    hasMenu: true,
    children: h.div.class("space-y-6 p-4").children(
      Object.entries(eventsByDay).map(([dateString, dayEvents], index) =>
        h.div
          .key(dateString)
          .class("flex gap-4")
          .children(
            h.div
              .class("w-1/5 flex-shrink-0")
              .children(
                h.div
                  .class("sticky top-0 z-10 px-2 pt-1")
                  .children(
                    h.span
                      .class(
                        `text-sm ${
                          index === 0 ? "text-primary" : "text-foreground-300"
                        }`,
                      )
                      .children(formatDate(dateString)),
                  ),
              ),
            h.div.class("flex-1 space-y-2").children(
              dayEvents.map((event) => {
                const isPassed = isEventPassed(event);
                return h.button
                  .key(event.id)
                  .attr("type", "button")
                  .attr("aria-label", `Event ${event.summary ?? ""}`)
                  .class(
                    "relative flex w-full cursor-pointer items-start gap-2 rounded-lg p-2 pl-5 text-left transition-colors hover:bg-zinc-700/30",
                  )
                  .style({
                    backgroundColor: `${eventColor(event, calendars)}10`,
                  })
                  .on("click", () => {
                    if (typeof window !== "undefined") {
                      window.location.assign("/calendar");
                    }
                    return DashboardMessage.Opened();
                  })
                  .children(
                    h.div
                      .class("absolute top-0 left-1 flex h-full items-center")
                      .children(
                        h.div
                          .class(
                            "mt-0.5 h-[80%] w-1 flex-shrink-0 rounded-full",
                          )
                          .style({
                            backgroundColor: eventColor(event, calendars),
                            opacity: isPassed ? "0.5" : "1",
                          }),
                      ),
                    h.div
                      .class("min-w-0 flex-1")
                      .children(
                        h.div
                          .class(
                            `text-base leading-tight font-medium ${
                              isPassed ? "text-zinc-500" : "text-white"
                            }`,
                          )
                          .children(event.summary ?? ""),
                        h.div
                          .class(
                            `mt-0.5 text-xs ${
                              isPassed ? "text-zinc-600" : "text-zinc-400"
                            }`,
                          )
                          .children(
                            event.start.dateTime !== null &&
                              event.start.dateTime !== undefined &&
                              event.end.dateTime !== null &&
                              event.end.dateTime !== undefined
                              ? eventTime(
                                  event.start.dateTime,
                                  event.end.dateTime,
                                )
                              : "All day",
                          ),
                      ),
                  );
              }),
            ),
          ),
      ),
    ),
  });
};

// ---------------------------------------------------------------------------
// Inbox todos
// ---------------------------------------------------------------------------

const todoHasMeta = (todo: Todo): boolean => {
  const labels = todo.labels ?? [];
  const subTodos = todo.sub_todo_count ?? 0;
  return (
    todo.priority !== "none" ||
    !!todo.due_date ||
    !!todo.scheduled_at ||
    !!todo.expires_at ||
    (todo.vfs_path ?? "") !== "" ||
    subTodos > 0 ||
    labels.length > 0
  );
};

const TodoItemMeta = (
  h: DashboardH,
  todo: Todo,
  project: Project | undefined,
  timezone: string | undefined,
) => {
  if (!todoHasMeta(todo)) return null;

  const labels = todo.labels ?? [];
  const subTodoCount = todo.sub_todo_count ?? 0;
  const subtasks = todo.subtasks ?? [];
  const completedSubtasks = subtasks.filter(
    (subtask) => subtask.completed,
  ).length;

  const due = todo.due_date ?? null;
  const scheduledAt = todo.scheduled_at ?? null;
  const expiresAt = todo.expires_at ?? null;
  const tracked = (todo.vfs_path ?? "") !== "";

  const dueToday = due !== null && isToday(due, todo.completed);
  const dueOverdue = due !== null && isOverdue(due, todo.completed);
  const dueChipClass = dueToday
    ? CHIP_SUCCESS
    : dueOverdue
      ? CHIP_DANGER
      : CHIP_DEFAULT;
  const priorityChipClass = PRIORITY_CHIP[todo.priority];

  return h.div
    .class("mt-2 flex flex-wrap items-center gap-1")
    .children(
      due !== null
        ? chip(
            h,
            dueChipClass,
            glyph(h, "CalendarCheckOut01", CHIP_ICON, 16, 16),
            formatDate(due),
          )
        : null,
      scheduledAt !== null
        ? chip(
            h,
            CHIP_PRIMARY,
            glyph(h, "Clock01", CHIP_ICON, 16, 16),
            scheduledLabel(scheduledAt, timezone),
          )
        : null,
      expiresAt !== null
        ? chip(
            h,
            CHIP_WARNING,
            glyph(h, "AlertCircle", CHIP_ICON, 16, 16),
            `Expires ${expiresLabel(expiresAt)}`,
          )
        : null,
      tracked
        ? chip(
            h,
            CHIP_TRACKED,
            glyph(h, "AiBrain", CHIP_ICON, 14, 14),
            "Tracked",
          )
        : null,
      subTodoCount > 0
        ? chip(
            h,
            CHIP_DEFAULT,
            glyph(h, "TaskDone01", CHIP_ICON, 15, 15),
            `${subTodoCount} sub-todos`,
          )
        : null,
      project !== undefined
        ? chip(
            h,
            CHIP_PLAIN,
            glyph(h, "Folder02", CHIP_ICON, 15, 15),
            project.name,
            project.color ?? undefined,
          )
        : null,
      h.div
        .class("flex items-center gap-1")
        .children(
          labels.map((label) =>
            chip(
              h,
              CHIP_DEFAULT,
              glyph(h, "Tag01", CHIP_ICON, 17, 17),
              capitalize(label),
            ).key(label),
          ),
        ),
      priorityChipClass !== null
        ? h.div
            .class("flex items-center gap-1")
            .children(
              chip(
                h,
                priorityChipClass,
                glyph(h, "Flag02", CHIP_ICON, 15, 15),
                capitalize(todo.priority),
              ),
            )
        : null,
      subtasks.length > 0
        ? chip(
            h,
            CHIP_PLAIN,
            glyph(h, "CheckmarkCircle02", CHIP_ICON, 15, 15),
            `${completedSubtasks}/${subtasks.length} checklist`,
          )
        : null,
    );
};

interface TitleSegment {
  readonly type: "text" | "url";
  readonly value: string;
  readonly start: number;
}

const parseTitle = (title: string): readonly TitleSegment[] => {
  const urlPattern = /https?:\/\/[^\s<>"']+(?<![.,!?;:])/g;
  const segments: TitleSegment[] = [];
  let lastIndex = 0;
  let match = urlPattern.exec(title);

  while (match !== null) {
    const matchStart = match.index;
    const matchEnd = matchStart + match[0].length;
    if (matchStart > lastIndex) {
      segments.push({
        type: "text",
        value: title.slice(lastIndex, matchStart),
        start: lastIndex,
      });
    }
    segments.push({ type: "url", value: match[0], start: matchStart });
    lastIndex = matchEnd;
    match = urlPattern.exec(title);
  }

  if (lastIndex < title.length) {
    segments.push({
      type: "text",
      value: title.slice(lastIndex),
      start: lastIndex,
    });
  }

  return segments;
};

const fallbackFavicon = (href: string): string => {
  try {
    return `https://www.google.com/s2/favicons?domain=${new URL(href).hostname}&sz=64`;
  } catch {
    return "";
  }
};

const linkPreview = (h: DashboardH, href: string) => {
  const favicon = fallbackFavicon(href);
  return h.a
    .attr("href", href)
    .attr("target", "_blank")
    .attr("rel", "noreferrer noopener")
    .attr("aria-label", `${href} (opens in new tab)`)
    .class(
      "underline decoration-zinc-500 underline-offset-2 transition-colors hover:text-primary text-white px-0.5 ",
    )
    .children(
      favicon !== ""
        ? h.img
            .attr("src", favicon)
            .attr("alt", "")
            .attr("aria-hidden", "true")
            .attr("width", "20")
            .attr("height", "20")
            .style({ verticalAlign: "-0.25em" })
            .class("mr-1 inline-block size-4 rounded-full")
        : null,
      href,
    );
};

const TodoTitleView = (h: DashboardH, title: string) => {
  if (title === "") return h.span().children("Untitled");

  const segments = parseTitle(title);
  if (segments.length === 1 && segments[0]?.type === "text") {
    return h.span().children(title);
  }

  return h
    .span()
    .children(
      segments.map((segment) =>
        segment.type === "url"
          ? linkPreview(h, segment.value).key(`url:${segment.start}`)
          : h.span().key(`text:${segment.start}`).children(segment.value),
      ),
    );
};

const normalizeCategory = (name: string): string =>
  name
    .toLowerCase()
    .trim()
    .replace(/[\s-]+/g, "_")
    .replace(/_+/g, "_")
    .replace(/(?:^_|_$)/g, "");

const categoryIcon = (h: DashboardH, category: string, size: number) => {
  const normalized = normalizeCategory(category);
  const aliased = CATEGORY_ALIASES[normalized] ?? normalized;
  const config = CATEGORY_ICONS[normalizeCategory(aliased)];
  if (config === undefined) return null;

  const image = "image" in config ? config.image : undefined;
  const inner =
    image === undefined
      ? glyph(
          h,
          "glyph" in config ? config.glyph : "Tools",
          config.color,
          size,
          size,
        )
      : h.img
          .attr("alt", `${category} Icon`)
          .attr("src", image)
          .attr(
            "width",
            image.toLowerCase().endsWith(".svg")
              ? String(size)
              : String(size * 3),
          )
          .attr(
            "height",
            image.toLowerCase().endsWith(".svg")
              ? String(size)
              : String(size * 3),
          )
          .style(
            image.toLowerCase().endsWith(".svg")
              ? {}
              : { width: `${size}px`, height: `${size}px` },
          )
          .class("aspect-square rounded-[18%] object-contain");

  return h.div
    .class("relative rounded-lg p-1")
    .children(
      h.div.class(`absolute inset-0 rounded-lg ${config.bg}`),
      h.div.class("relative").children(inner),
    );
};

const WorkflowCategoryIcons = (
  h: DashboardH,
  categories: readonly string[],
  iconSize: number,
  maxIcons: number,
  variant: "row" | "workflow",
) => {
  const unique = variant === "row" ? [...categories] : [...new Set(categories)];
  const displayIcons = unique.slice(0, maxIcons);
  const wrapperClass =
    variant === "row"
      ? "relative flex min-w-7 items-center justify-center"
      : "relative flex min-w-8 items-center justify-center";

  return h.div.class("flex min-h-8 items-center -space-x-1.5").children(
    displayIcons.map((category, index) => {
      const icon = categoryIcon(h, category, iconSize);
      if (icon === null) return null;
      return h.div
        .key(category)
        .class(wrapperClass)
        .style({
          rotate:
            displayIcons.length > 1
              ? index % 2 === 0
                ? "8deg"
                : "-8deg"
              : "0deg",
          zIndex: String(index),
        })
        .children(icon);
    }),
    unique.length > maxIcons
      ? variant === "row"
        ? h.div
            .class(
              "z-0 flex size-[28px] min-h-[28px] min-w-[28px] items-center justify-center rounded-lg bg-zinc-700/60 text-xs text-foreground-500",
            )
            .children(`+${unique.length - maxIcons}`)
        : h.div
            .class(
              "z-0 flex items-center justify-center rounded-lg bg-zinc-700/60 text-foreground-500",
            )
            .style({
              width: `${iconSize + 7}px`,
              height: `${iconSize + 7}px`,
              minWidth: `${iconSize + 7}px`,
              minHeight: `${iconSize + 7}px`,
              fontSize: `${Math.max(10, iconSize * 0.5)}px`,
            })
            .children(`+${unique.length - maxIcons}`)
      : null,
  );
};

const TodoRow = (
  h: DashboardH,
  todo: Todo,
  project: Project | undefined,
  timezone: string | undefined,
) => {
  const checkboxClass = `${CHECKBOX_BASE} ${
    todo.completed ? CHECKBOX_COLOR.none : CHECKBOX_COLOR[todo.priority]
  } mt-1 ${
    todo.completed
      ? ""
      : `${PRIORITY_RING[todo.priority]} border-dashed! border-1 before:border-0! bg-zinc-900`
  }`;
  const description = todo.description;
  const categories = todo.workflow_categories ?? [];
  const tracked = (todo.vfs_path ?? "") !== "";

  return h.div
    .key(todo.id)
    .class(
      `pointer-events-auto relative w-full rounded-xl p-2 pl-3 mb-0 group hover:bg-zinc-800/50 ${
        todo.completed ? "opacity-30" : ""
      }`,
    )
    .children(
      h.button
        .attr("type", "button")
        .attr("aria-label", `Open todo ${todo.title}`)
        .class("absolute inset-0 z-10 rounded-xl"),
      h.div
        .class(
          "pointer-events-none relative z-20 flex h-full items-start gap-2",
        )
        .children(
          h.div.class("pointer-events-auto").children(
            h.label
              .class(
                "group relative max-w-fit inline-flex items-center justify-start cursor-pointer tap-highlight-transparent p-2 -m-2 select-none rounded-full has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-focus has-[:focus-visible]:ring-offset-2 has-[:focus-visible]:ring-offset-background",
              )
              .attr("data-selected", todo.completed ? "true" : "false")
              .children(
                h.input
                  .attr("type", "checkbox")
                  .attr("aria-label", `Toggle ${todo.title}`)
                  .checked(todo.completed)
                  .class(
                    "font-inherit text-[100%] leading-[1.15] m-0 p-0 overflow-visible box-border absolute top-0 w-full h-full opacity-[0.0001] z-[1] cursor-pointer disabled:cursor-default",
                  )
                  .on("change", ({ checked }) =>
                    DashboardMessage.RequestedToggle({
                      id: todo.id,
                      completed: checked,
                    }),
                  ),
                h.span
                  .attr("aria-hidden", "true")
                  .class(checkboxClass)
                  .children(checkIcon(h)),
              ),
          ),
          h.div.class("min-w-0 flex-1").children(
            h.div.children(
              h.h4
                .style({
                  display: "-webkit-box",
                  webkitBoxOrient: "vertical",
                  webkitLineClamp: "2",
                  overflow: "hidden",
                })
                .class(
                  `text-base font-normal ${
                    todo.completed ? "text-zinc-500 line-through" : ""
                  }`,
                )
                .children(TodoTitleView(h, todo.title)),
              description !== null &&
                description !== undefined &&
                description !== ""
                ? h.p
                    .class("mt-1 text-xs text-zinc-500 line-clamp-1")
                    .children(description)
                : null,
            ),
            TodoItemMeta(h, todo, project, timezone),
          ),
          !tracked && categories.length > 0
            ? WorkflowCategoryIcons(h, categories, 22, 3, "row")
            : null,
          h.div
            .class(
              "flex h-full min-h-full justify-center items-center self-center group-hover:opacity-100 opacity-0 transition",
            )
            .children(chevronRight(h)),
        ),
    );
};

const InboxTodosCard = (
  h: DashboardH,
  todos: readonly Todo[],
  projects: readonly Project[],
  timezone: string | undefined,
  initialLoading: boolean,
) => {
  const isEmpty = !initialLoading && todos.length === 0;
  const projectById = new Map(projects.map((project) => [project.id, project]));

  return BaseCard(h, {
    title: "Inbox Todos",
    icon: "CheckmarkCircle02",
    isFetching: initialLoading,
    isEmpty,
    emptyMessage: "No todos in your inbox",
    onRefresh: true,
    hasMenu: true,
    children: initialLoading
      ? h.div
          .class("flex h-full items-center justify-center")
          .children(
            h.div
              .class("animate-spin")
              .children(glyph(h, "Loading02", "h-8 w-8 text-zinc-500")),
          )
      : h.div
          .class("space-y-0")
          .children(
            todos
              .slice(0, 5)
              .map((todo) =>
                TodoRow(
                  h,
                  todo,
                  projectById.get(todo.project_id ?? ""),
                  timezone,
                ),
              ),
          ),
  });
};

// ---------------------------------------------------------------------------
// Workflows
// ---------------------------------------------------------------------------

const WorkflowRow = (h: DashboardH, workflow: Workflow) =>
  h.button
    .key(workflow.id)
    .attr("type", "button")
    .class(
      "flex w-full cursor-pointer items-center gap-3 rounded-2xl bg-zinc-800/50 p-3 text-left transition-colors hover:bg-zinc-700/50",
    )
    .on("click", () => {
      if (typeof window !== "undefined") {
        window.location.assign(
          `/workflows?id=${encodeURIComponent(workflow.id)}`,
        );
      }
      return DashboardMessage.Opened();
    })
    .children(
      h.div
        .class("relative flex h-10 shrink-0 items-center justify-center")
        .children(
          WorkflowCategoryIcons(
            h,
            (workflow.steps ?? []).map((step) => step.category),
            24,
            4,
            "workflow",
          ),
        ),
      h.div
        .class("min-w-0 flex-1")
        .children(
          h.h3
            .class("font-medium text-white line-clamp-1")
            .children(workflow.title),
          workflow.description !== null &&
            workflow.description !== undefined &&
            workflow.description !== ""
            ? h.p
                .class("mt-0.5 text-xs text-zinc-400 line-clamp-1")
                .children(workflow.description)
            : null,
        ),
    );

const WorkflowsCard = (h: DashboardH, workflows: readonly Workflow[]) =>
  BaseCard(h, {
    title: "Workflows",
    icon: "WorkflowSquare05",
    isEmpty: workflows.length === 0,
    emptyMessage: "No workflows created yet",
    hasMenu: true,
    children: h.div
      .class("space-y-2 p-4")
      .children(
        workflows.slice(0, 5).map((workflow) => WorkflowRow(h, workflow)),
      ),
  });

// ---------------------------------------------------------------------------
// Recent conversations
// ---------------------------------------------------------------------------

const ConversationRow = (h: DashboardH, conversation: DashboardConversation) =>
  h.button
    .key(conversation.conversation_id)
    .attr("type", "button")
    .class(
      "flex w-full cursor-pointer items-start gap-3 p-4 text-left transition-colors hover:bg-zinc-700/30",
    )
    .on("click", () => {
      if (typeof window !== "undefined") {
        window.location.assign(
          `/chat/${encodeURIComponent(conversation.conversation_id)}`,
        );
      }
      return DashboardMessage.Opened();
    })
    .children(
      h.div.class("min-w-0 flex-1 flex justify-between").children(
        h.div
          .class("")
          .children(
            h.div
              .class("flex items-start justify-between gap-2")
              .children(
                h.h3
                  .class("text-base font-medium text-white line-clamp-1")
                  .children(conversation.title),
                conversation.starred
                  ? h.span.class("flex-shrink-0 text-yellow-500").children("★")
                  : null,
              ),
            conversation.description !== ""
              ? h.p
                  .class("mt-1 text-xs text-zinc-400 line-clamp-2")
                  .children(conversation.description)
              : null,
          ),
        h.div.class("mt-2 flex items-center gap-1").children(
          chip(
            h,
            CHIP_DEFAULT,
            glyph(h, "MessageMultiple02", "mx-1", 15, 15),
            `${conversation.messageCount} ${
              conversation.messageCount === 1 ? "message" : "messages"
            }`,
          ),
          chip(
            h,
            CHIP_DEFAULT,
            glyph(h, "Calendar03", "mx-1", 15, 15),
            new Date(conversation.updated_at).toLocaleDateString("en-US", {
              timeZone: browserTimezone(),
            }),
          ),
          conversation.is_system_generated
            ? h.div
                .class(CHIP_DEFAULT)
                .children(
                  h.span.class(CHIP_CONTENT).children(discordIcon(h, 13, 13)),
                )
            : null,
        ),
      ),
    );

const ConversationsCard = (
  h: DashboardH,
  conversations: readonly DashboardConversation[],
  loading: boolean,
) =>
  BaseCard(h, {
    title: "Recent Conversations",
    icon: "MessageMultiple02",
    isFetching: loading,
    isEmpty: conversations.length === 0 && !loading,
    emptyMessage: "No recent conversations",
    hasMenu: true,
    children: h.div
      .class("space-y-0")
      .children(
        conversations
          .slice(0, 20)
          .map((conversation) => ConversationRow(h, conversation)),
      ),
  });

// ---------------------------------------------------------------------------
// The greeting summary
// ---------------------------------------------------------------------------

interface SummarySection {
  readonly key: string;
  readonly glyphName: string;
  readonly iconClass: string;
  readonly count: number;
  readonly label: string;
}

const buildSections = (counts: {
  readonly todaysMeetings: number;
  readonly tasksDue: number;
  readonly overdueTodosCount: number;
  readonly unreadEmailsCount: number;
  readonly activeWorkflows: number;
}): readonly SummarySection[] => {
  const sections: SummarySection[] = [];
  if (counts.todaysMeetings > 0) {
    sections.push({
      key: "meetings",
      glyphName: "Calendar03",
      iconClass: "w-7 h-7 text-blue-400",
      count: counts.todaysMeetings,
      label: counts.todaysMeetings === 1 ? "meeting" : "meetings",
    });
  }
  if (counts.tasksDue > 0) {
    sections.push({
      key: "tasks",
      glyphName: "CheckmarkCircle02",
      iconClass: "w-7 h-7 text-emerald-400",
      count: counts.tasksDue,
      label: counts.tasksDue === 1 ? "task due" : "tasks due",
    });
  }
  if (counts.overdueTodosCount > 0) {
    sections.push({
      key: "overdue",
      glyphName: "Alert01",
      iconClass: "w-7 h-7 text-red-500",
      count: counts.overdueTodosCount,
      label: counts.overdueTodosCount === 1 ? "overdue task" : "overdue tasks",
    });
  }
  if (counts.unreadEmailsCount > 0) {
    sections.push({
      key: "emails",
      glyphName: "Mail01",
      iconClass: "w-7 h-7 text-sky-400",
      count: counts.unreadEmailsCount,
      label: counts.unreadEmailsCount === 1 ? "unread email" : "unread emails",
    });
  }
  if (counts.activeWorkflows > 0) {
    sections.push({
      key: "workflows",
      glyphName: "Zap",
      iconClass: "w-7 h-7 text-amber-500",
      count: counts.activeWorkflows,
      label: counts.activeWorkflows === 1 ? "workflow" : "workflows",
    });
  }
  return sections;
};

const SummaryItem = (h: DashboardH, section: SummarySection) =>
  h.span
    .class("inline-flex items-center gap-1.5")
    .children(
      glyph(h, section.glyphName, section.iconClass),
      h.span.class("font-medium text-white").children(String(section.count)),
      h.span().children(section.label),
    );

const DashboardSummary = (
  h: DashboardH,
  sections: readonly SummarySection[],
  hasTodayItems: boolean,
) => {
  const firstLineSections = sections.slice(0, 2);
  const secondLineSections = sections.slice(2);

  return h.div.class("flex flex-col gap-1").children(
    h.div
      .class(
        "flex flex-wrap items-center gap-x-1.5 gap-y-2 text-3xl text-zinc-500",
      )
      .children(
        h.span().children("You have"),
        firstLineSections.map((section, index) =>
          h.span
            .key(section.key)
            .children(
              SummaryItem(h, section),
              index < firstLineSections.length - 1
                ? h.span().children(",")
                : null,
              index === firstLineSections.length - 1 &&
                secondLineSections.length === 0 &&
                hasTodayItems
                ? h.span().children(" today")
                : null,
              index === firstLineSections.length - 1 &&
                secondLineSections.length === 0 &&
                !hasTodayItems
                ? h.span().children(".")
                : null,
              index === firstLineSections.length - 1 &&
                secondLineSections.length > 0
                ? h.span().children(",")
                : null,
            ),
        ),
      ),
    secondLineSections.length > 0
      ? h.div
          .class(
            "flex flex-wrap items-center gap-x-1.5 gap-y-2 text-3xl text-zinc-500",
          )
          .children(
            secondLineSections.map((section, index) =>
              h.span
                .key(section.key)
                .children(
                  SummaryItem(h, section),
                  index < secondLineSections.length - 1
                    ? h.span().children(",")
                    : null,
                  index === secondLineSections.length - 2
                    ? h.span().children(" and")
                    : null,
                  index === secondLineSections.length - 1 && hasTodayItems
                    ? h.span().children(" today.")
                    : null,
                  index === secondLineSections.length - 1 && !hasTodayItems
                    ? h.span().children(".")
                    : null,
                ),
            ),
          )
      : null,
  );
};

// ---------------------------------------------------------------------------
// The inert composer
// ---------------------------------------------------------------------------

const composerToolbarButton = (
  h: DashboardH,
  extraClass: string,
  label: string,
  icon: View.Content<typeof DashboardMessage.Type, never>,
  dot: boolean,
) =>
  h.button
    .attr("type", "button")
    .attr("aria-label", label)
    .class(`${SHADCN_ICON_BUTTON} ${extraClass}`)
    .children(
      icon,
      dot
        ? h.span
            .attr("aria-hidden", "true")
            .class(
              "absolute -top-0 -right-0 h-2 w-2 rounded-full bg-primary opacity-0 transition",
            )
        : null,
    );

const DummyComposer = (h: DashboardH) =>
  h.div.class("flex w-full max-w-none flex-col mx-0 items-stretch").children(
    h.div.class("searchbar_container relative w-full pb-1").children(
      h.div.class("searchbar absolute bottom-full z-200 -mb-3 w-full max-w-lg"),
      h.div
        .class("relative z-2 w-full rounded-3xl bg-zinc-800 px-1 pt-1 pb-2")
        .children(
          h.form
            .attr("aria-label", "Demo chat input - not a real form submission")
            .attr("data-demo", "true")
            .children(
              h.div
                .class("group flex flex-col w-full")
                .children(
                  h.div
                    .class(
                      "relative w-full inline-flex tap-highlight-transparent flex-row items-center gap-3 bg-default-100 data-[hover=true]:bg-zinc-800 px-3 shadow-none h-12 min-h-12 rounded-large",
                    )
                    .children(
                      h.div
                        .class(
                          "inline-flex w-full items-center h-full box-border items-center",
                        )
                        .children(
                          h.textarea
                            .attr("placeholder", "What can I do for you today?")
                            .attr("rows", "1")
                            .class(
                              "w-full font-normal bg-transparent !outline-solid outline-transparent placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent text-medium dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden",
                            )
                            .style({ resize: "none" }),
                          h.div
                            .class(
                              "flex items-center gap-1 text-xs text-nowrap text-foreground-500",
                            )
                            .children(
                              h.kbd
                                .class(
                                  "px-1.5 py-0.5 inline-flex space-x-0.5 items-center font-sans font-normal text-center text-small shadow-small bg-zinc-700 text-foreground-600 rounded-small",
                                )
                                .children(h.span().children("/")),
                              "for tools",
                            ),
                        ),
                    ),
                ),
            ),
          h.div.class("flex items-center justify-between px-2 pt-1").children(
            h.div
              .class("flex items-center justify-start gap-2")
              .children(
                composerToolbarButton(
                  h,
                  "group relative h-9 w-9 rounded-full border-none bg-zinc-700 p-0 hover:bg-zinc-600/90",
                  "Add context or attach files",
                  glyph(
                    h,
                    "PlusSign",
                    "min-h-[23px] min-w-[23px] text-zinc-400!",
                  ),
                  true,
                ),
                composerToolbarButton(
                  h,
                  "group w- relative h-9 rounded-full border-none bg-zinc-700 p-0 text-zinc-400 hover:bg-zinc-600/90",
                  "Browse all tools",
                  glyph(h, "Tools", "min-h-[23px] min-w-[23px]", 30, 30),
                  false,
                ),
              ),
            h.button
              .attr("type", "submit")
              .attr("aria-label", "Send message")
              .attr("disabled", "")
              .class(
                `${SHADCN_ICON_BUTTON} h-9 w-9 rounded-full bg-primary p-0 text-xl hover:bg-primary/90 disabled:opacity-50`,
              )
              .children(glyph(h, "ArrowUp02", "min-h-5 min-w-5", 40, 40)),
          ),
        ),
    ),
  );

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

const DashboardPageDef = Html.component({
  name: "DashboardPage",
  props: Schema.Struct({
    conversations: Schema.optional(DASHBOARD_CONVERSATIONS),
    conversationsLoading: Schema.optional(Schema.Boolean),
  }),
  model: Schema.Struct({}),
  message: DashboardMessage,
  queries: {
    user: { query: GetCurrentUser, args: () => ({}) },
    firstSteps: { query: GetFirstSteps, args: () => ({}) },
    counts: { query: GetTodoCounts, args: () => ({}) },
    todos: { query: ListInboxTodos, args: () => ({}) },
    projects: { query: ListDashboardProjects, args: () => ({}) },
    workflows: { query: ListWorkflows, args: () => ({}) },
    events: { query: ListDashboardEvents, args: () => eventWindow() },
    calendars: { query: ListDashboardCalendars, args: () => ({}) },
    emails: { query: ListUnreadEmails, args: () => ({}) },
    integrations: { query: GetIntegrationStates, args: () => ({}) },
  },
});

export const DashboardPageNoDeps = DashboardPageDef.make({
  init: () => ({}),

  update: {
    RequestedToggle: ($, { id, completed }) =>
      $.run(ToggleInboxTodo.make({ id, completed })),
    ToggledTodo: ($) => $.model,
    FailedToggle: ($) => $.model,
    Opened: ($) => $.model,
  },

  view: (h) => {
    const user = AsyncResult.getOrElse(h.queries.user, () => undefined);
    const firstSteps = AsyncResult.getOrElse(
      h.queries.firstSteps,
      () => undefined,
    );
    const counts = AsyncResult.getOrElse(h.queries.counts, () => undefined);
    const todos = AsyncResult.getOrElse(h.queries.todos, () => []);
    const projects = AsyncResult.getOrElse(h.queries.projects, () => []);
    const workflows = AsyncResult.getOrElse(h.queries.workflows, () => []);
    const events = AsyncResult.getOrElse(h.queries.events, () => []);
    const calendars = AsyncResult.getOrElse(h.queries.calendars, () => []);
    const emails = AsyncResult.getOrElse(h.queries.emails, () => []);
    const integrations = AsyncResult.getOrElse(
      h.queries.integrations,
      () => undefined,
    );
    const conversations = h.props.conversations ?? [];

    const isLoading =
      AsyncResult.isInitial(h.queries.counts) ||
      AsyncResult.isInitial(h.queries.todos) ||
      AsyncResult.isInitial(h.queries.events) ||
      AsyncResult.isInitial(h.queries.calendars) ||
      AsyncResult.isInitial(h.queries.workflows) ||
      AsyncResult.isInitial(h.queries.emails);

    const today = new Date().toDateString();
    const calendarState = integrationState(integrations, "googlecalendar");
    const gmailState = integrationState(integrations, "gmail");
    const todaysMeetings =
      calendarState === "connected"
        ? events.filter((event) => {
            const startDate = event.start.dateTime ?? event.start.date;
            if (startDate === null || startDate === undefined) return false;
            return new Date(startDate).toDateString() === today;
          }).length
        : 0;
    const activeWorkflows = workflows.filter(
      (workflow) => workflow.activated === true,
    ).length;
    const tasksDue = counts?.today ?? 0;
    const overdueTodosCount = counts?.overdue ?? 0;
    const unreadEmailsCount = gmailState === "connected" ? emails.length : 0;

    const hasTodayItems = todaysMeetings > 0 || tasksDue > 0;
    const hasData =
      hasTodayItems ||
      overdueTodosCount > 0 ||
      unreadEmailsCount > 0 ||
      activeWorkflows > 0;

    const sections = buildSections({
      todaysMeetings,
      tasksDue,
      overdueTodosCount,
      unreadEmailsCount,
      activeWorkflows,
    });

    const greeting = simpleTimeGreeting();
    const firstName = user?.name?.split(" ")[0] ?? "";
    const picture = user?.picture ?? "";

    return h.div
      .class(
        "flex flex-col p-6 pt-0 min-h-screen h-fit overflow-y-scroll outline-none",
      )
      .children(
        h.div
          .class("flex flex-col p-3 mb-6 space-y-1")
          .children(
            h.div
              .class("flex items-center gap-3 mb-5")
              .children(
                h.h2
                  .class("text-4xl font-medium text-zinc-700")
                  .children(greeting),
                h.div
                  .class("flex items-center gap-2")
                  .children(
                    picture !== ""
                      ? avatar(h, picture, user?.name || "User")
                      : null,
                    h.h1
                      .class("font-medium text-4xl text-zinc-700")
                      .children(firstName, h.span.class("ml-4").children(":)")),
                  ),
              ),
            isLoading
              ? h.div
                  .class("space-y-2")
                  .children(
                    h.div
                      .attr("data-loaded", "false")
                      .class(`${SKELETON_BASE} h-7 w-[30vw] rounded-lg`)
                      .children(h.div.class(SKELETON_CONTENT)),
                    h.div
                      .attr("data-loaded", "false")
                      .class(`${SKELETON_BASE} h-7 w-[50vw] rounded-lg`)
                      .children(h.div.class(SKELETON_CONTENT)),
                  )
              : hasData
                ? DashboardSummary(h, sections, hasTodayItems)
                : h.p
                    .class("text-lg text-zinc-400")
                    .children("Your day is clear. Time to plan ahead!"),
          ),
        // DashboardComposer: the demo composer is inert; one invisible overlay
        // opens the chat.
        h.div.class("relative mb-10 w-full px-4 sm:w-1/2 sm:px-0").children(
          h.div
            .attr("inert", "true")
            .class("pointer-events-none [&_.searchbar_container]:pt-0 px-4")
            .children(DummyComposer(h)),
          h.button
            .attr("type", "button")
            .attr("aria-label", "Start a conversation")
            .class(
              "absolute inset-0 z-10 w-full cursor-text border-0 bg-transparent p-0",
            )
            .on("click", () => {
              if (typeof window !== "undefined") {
                window.location.assign("/c");
              }
              return DashboardMessage.Opened();
            }),
        ),
        h.div
          .class(
            "relative flex h-fit w-full snap-start flex-col items-center justify-center",
          )
          .children(
            h.div
              .class(
                "mb-20 grid min-h-screen w-full grid-cols-1 grid-rows-1 sm:grid-cols-2 sm:space-y-0",
              )
              .children(
                FirstStepsCard(h, firstSteps?.steps ?? []),
                UnreadEmailsCard(
                  h,
                  emails,
                  gmailState,
                  AsyncResult.isInitial(h.queries.emails),
                ),
                UpcomingEventsCard(h, events, calendars, calendarState),
                InboxTodosCard(
                  h,
                  todos,
                  projects,
                  user?.timezone ?? undefined,
                  AsyncResult.isInitial(h.queries.todos),
                ),
                WorkflowsCard(h, workflows),
                ConversationsCard(
                  h,
                  conversations,
                  h.props.conversationsLoading === true,
                ),
              ),
          ),
      );
  },
});

export const DashboardPage = DashboardPageNoDeps.pipe(
  Component.provide([
    GetCurrentUser.layer,
    GetFirstSteps.layer,
    GetTodoCounts.layer,
    ListInboxTodos.layer,
    ListDashboardProjects.layer,
    ListWorkflows.layer,
    ListDashboardEvents.layer,
    ListDashboardCalendars.layer,
    ListUnreadEmails.layer,
    GetIntegrationStates.layer,
    ToggleInboxTodo.layer,
  ]),
);

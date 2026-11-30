import { Command, Component } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Todo } from "../../domain/Todo";
import { Api } from "../../services/Api";
import { DASHBOARD_CONVERSATIONS, DashboardMessage } from "./dashboard.types";
import { DummyComposer } from "./dashboardComposer";
import { ConversationsCard } from "./dashboardConversations";
import {
  eventWindow,
  GetCurrentUser,
  GetFirstSteps,
  GetIntegrationStates,
  GetTodoCounts,
  integrationState,
  ListDashboardCalendars,
  ListDashboardEvents,
  ListDashboardProjects,
  ListInboxTodos,
  ListUnreadEmails,
  ListWorkflows,
  simpleTimeGreeting,
} from "./dashboardData";
import { UnreadEmailsCard } from "./dashboardEmails";
import { UpcomingEventsCard } from "./dashboardEvents";
import { FirstStepsCard } from "./dashboardFirstSteps";
import { buildSections, DashboardSummary } from "./dashboardSummary";
import { InboxTodosCard } from "./dashboardTodos";
import { avatar, SKELETON_BASE, SKELETON_CONTENT } from "./dashboardUi";
import { WorkflowsCard } from "./dashboardWorkflows";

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

export { DashboardMessage } from "./dashboard.types";

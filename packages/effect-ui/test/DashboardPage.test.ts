import { Query } from "@effect/ui";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect, Layer } from "effect";
import {
  DashboardMessage,
  DashboardPageNoDeps,
  ToggleInboxTodo,
} from "../src/pages/dashboard/DashboardPage";
import {
  eventWindow,
  GetCurrentUser,
  GetFirstSteps,
  GetIntegrationStates,
  GetTodoCounts,
  ListDashboardCalendars,
  ListDashboardEvents,
  ListDashboardProjects,
  ListInboxTodos,
  ListUnreadEmails,
  ListWorkflows,
} from "../src/pages/dashboard/dashboardData";
import { Api, type ApiError } from "../src/services/Api";

const now = new Date();
const todayAtNoon = new Date(new Date().setHours(12, 0, 0, 0)).toISOString();
const tomorrowAtNoon = new Date(
  new Date().setDate(now.getDate() + 1),
).toISOString();

const user = {
  user_id: "user-1",
  name: "Aryan Sharma",
  email: "aryan@example.com",
  picture: "https://example.com/avatar.png",
  timezone: "Asia/Kolkata",
};

const firstSteps = {
  collapsed: false,
  steps: [
    { key: "say_hi" as const, done: false },
    { key: "connect_integration" as const, done: true },
    { key: "link_platform" as const, done: false },
    { key: "create_workflow" as const, done: false },
  ],
};

const counts = {
  completed: 0,
  inbox: 2,
  overdue: 1,
  today: 2,
  upcoming: 0,
};

const todo = {
  id: "todo-1",
  title: "Buy milk",
  completed: false,
  priority: "high" as const,
  description: "Two litres",
  due_date: todayAtNoon,
  labels: ["errand"],
  project_id: "project-1",
  sub_todo_count: 0,
  subtasks: [],
  created_at: "2026-11-28T00:00:00.000Z",
};

const project = {
  id: "project-1",
  name: "Home",
  color: "#00bbff",
};

const workflows = [
  {
    id: "workflow-1",
    title: "Morning brief",
    description: "Summarise my day",
    activated: true,
    steps: [{ category: "gmail" }, { category: "googlecalendar" }],
  },
  {
    id: "workflow-2",
    title: "Weekly review",
    description: "Wrap the week",
    activated: false,
    steps: [{ category: "notion" }],
  },
];

const events = [
  {
    id: "event-1",
    summary: "Standup",
    start: { dateTime: todayAtNoon },
    end: { dateTime: todayAtNoon },
  },
  {
    id: "event-2",
    summary: "Retro",
    start: { dateTime: tomorrowAtNoon },
    end: { dateTime: tomorrowAtNoon },
  },
];

const calendars = [{ id: "cal-1", name: "Work", backgroundColor: "#00bbff" }];

const emails = [
  {
    id: "email-1",
    from: "Ada Lovelace <ada@example.com>",
    subject: "Hello from Ada",
    time: new Date().toISOString(),
    threadId: "thread-1",
  },
];

const integrations = {
  statuses: { gmail: true, googlecalendar: true },
  integrations: [
    { id: "gmail", status: "connected" },
    { id: "googlecalendar", status: "connected" },
  ],
};

const conversation = {
  conversation_id: "conversation-1",
  title: "Launch plan",
  description: "Talk through the launch",
  starred: false,
  is_system_generated: false,
  updated_at: new Date().toISOString(),
  messageCount: 3,
};

const queries = {
  user,
  firstSteps,
  counts,
  todos: [todo],
  projects: [project],
  workflows,
  events,
  calendars,
  emails,
  integrations,
};

it.effect("the loaded dashboard renders every widget", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(DashboardPageNoDeps, {
      conversations: [conversation],
      conversationsLoading: false,
    });
    scene.given({}, queries);

    scene.expect(Locator.text("You have")).toExist();
    scene.expect(Locator.text("First steps")).toExist();
    scene.expect(Locator.text("Say hi")).toExist();
    scene.expect(Locator.text("Unread emails")).toExist();
    scene.expect(Locator.text("Hello from Ada")).toExist();
    scene.expect(Locator.text("Upcoming events")).toExist();
    scene.expect(Locator.text("Standup")).toExist();
    scene.expect(Locator.text("Inbox Todos")).toExist();
    scene.expect(Locator.text("Buy milk")).toExist();
    scene.expect(Locator.text("Workflows")).toExist();
    scene.expect(Locator.text("Morning brief")).toExist();
    scene.expect(Locator.text("Recent Conversations")).toExist();
    scene.expect(Locator.text("Launch plan")).toExist();
  }),
);

it.effect("an empty widget keeps its own empty state", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(DashboardPageNoDeps, {
      conversations: [],
      conversationsLoading: false,
    });
    scene.given({}, { ...queries, events: [] });

    scene.expect(Locator.text("Upcoming events")).toExist();
    scene.expect(Locator.text("No upcoming events")).toExist();
    scene.expect(Locator.text("Standup")).toBeAbsent();
  }),
);

it.effect("the five card bodies ask for their own endpoints", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(DashboardPageNoDeps, {
      conversations: [conversation],
      conversationsLoading: false,
    });
    scene.given({}, queries);

    scene.expect(Locator.text("Ask GAIA")).toExist();
    scene.expect(Locator.text("No unread emails")).toBeAbsent();
    scene.expect(Locator.text("No workflows created yet")).toBeAbsent();
    scene.expect(Locator.text("No recent conversations")).toBeAbsent();
  }),
);

it.effect("a disconnected integration renders its connect card", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(DashboardPageNoDeps, {
      conversations: [],
      conversationsLoading: false,
    });
    scene.given(
      {},
      {
        ...queries,
        integrations: {
          statuses: { gmail: false, googlecalendar: false },
          integrations: [
            { id: "gmail", status: "not_connected" },
            { id: "googlecalendar", status: "not_connected" },
          ],
        },
      },
    );

    scene.expect(Locator.text("Connect Your Gmail")).toExist();
    scene.expect(Locator.text("Connect Your Calendar")).toExist();
  }),
);

it.effect("the inert composer keeps its placeholder and chat overlay", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(DashboardPageNoDeps, {});
    scene.given({}, queries);

    scene
      .expect(HtmlLocator.placeholder("What can I do for you today?"))
      .toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Start a conversation" }))
      .toExist();
    scene.expect(Locator.text("for tools")).toExist();
  }),
);

it.effect("the inbox row's checkbox issues ToggleInboxTodo", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(DashboardPageNoDeps, {});
    scene.given({}, queries);

    scene.click(HtmlLocator.role("checkbox", { name: "Toggle Buy milk" }));
    scene.expectExact(ToggleInboxTodo);
    scene.resolve(ToggleInboxTodo, DashboardMessage.ToggledTodo());
  }),
);

it.effect("every widget asks for its React endpoint", () =>
  Effect.gen(function* () {
    const paths: string[] = [];
    const responses: ReadonlyArray<readonly [string, unknown]> = [
      ["/gmail/search", { messages: [] }],
      ["/todos/counts", counts],
      ["/todos?", { data: [] }],
      ["/projects", []],
      ["/workflows", { workflows: [] }],
      ["/calendar/events", { events: [] }],
      ["/calendar/list", { items: [] }],
      ["/user/me", user],
      ["/user/first-steps", firstSteps],
      ["/integrations/status", { statuses: {} }],
      ["/integrations/me/snapshot", { integrations: [] }],
    ];
    const response = (path: string) =>
      responses.find(([prefix]) => path.startsWith(prefix))?.[1] ?? {};

    const FakeApi = Layer.succeed(
      Api,
      Api.of({
        request: <A>(path: string): Effect.Effect<A, ApiError> =>
          Effect.sync(() => {
            paths.push(path);
            return response(path) as A;
          }),
      }),
    );

    const layer = Layer.mergeAll(
      GetCurrentUser.layer.pipe(Layer.provide(FakeApi)),
      GetFirstSteps.layer.pipe(Layer.provide(FakeApi)),
      GetTodoCounts.layer.pipe(Layer.provide(FakeApi)),
      ListInboxTodos.layer.pipe(Layer.provide(FakeApi)),
      ListDashboardProjects.layer.pipe(Layer.provide(FakeApi)),
      ListWorkflows.layer.pipe(Layer.provide(FakeApi)),
      ListDashboardEvents.layer.pipe(Layer.provide(FakeApi)),
      ListDashboardCalendars.layer.pipe(Layer.provide(FakeApi)),
      ListUnreadEmails.layer.pipe(Layer.provide(FakeApi)),
      GetIntegrationStates.layer.pipe(Layer.provide(FakeApi)),
    );

    yield* Effect.gen(function* () {
      yield* (yield* GetCurrentUser)({});
      yield* (yield* GetFirstSteps)({});
      yield* (yield* GetTodoCounts)({});
      yield* (yield* ListInboxTodos)({});
      yield* (yield* ListDashboardProjects)({});
      yield* (yield* ListWorkflows)({});
      yield* (yield* ListDashboardEvents)(eventWindow());
      yield* (yield* ListDashboardCalendars)({});
      yield* (yield* ListUnreadEmails)({});
      yield* (yield* GetIntegrationStates)({});
    }).pipe(Effect.provide(layer));

    const window = eventWindow();
    assert.deepStrictEqual(
      paths.slice().sort(),
      [
        "/user/me",
        "/user/first-steps",
        "/todos/counts",
        "/todos?completed=false",
        "/projects",
        "/workflows",
        `/calendar/events?max_results=${window.maxResults}&start_date=${window.startDate}&end_date=${window.endDate}`,
        "/calendar/list",
        "/gmail/search?is_read=false&max_results=10",
        "/integrations/status",
        "/integrations/me/snapshot",
      ].sort(),
    );
  }).pipe(Effect.provide(Query.layer())),
);

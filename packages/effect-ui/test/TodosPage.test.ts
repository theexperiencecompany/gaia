import { Query } from "@effect/ui";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect, Layer } from "effect";
import {
  ListTodos,
  MeasureTodoRows,
  type TodosFilters,
  TodosMessage,
  TodosPageNoDeps,
  ToggleTodo,
  todosQuery,
} from "../src/pages/todos/TodosPage";
import {
  clearTodosShellSummary,
  getTodosShellSummary,
  PublishTodosShell,
  publishTodosShellSummary,
  todosShellCount,
} from "../src/pages/todos/todosShell";
import { Api, type ApiError } from "../src/services/Api";

const todayAtNoon = new Date(new Date().setHours(12, 0, 0, 0)).toISOString();
const inThreeDays = new Date(
  Date.now() + 3 * 24 * 60 * 60 * 1000,
).toISOString();

const todo = {
  id: "todo-1",
  title: "Buy milk",
  completed: false,
  priority: "medium" as const,
  due_date: null,
  created_at: "2026-11-28T00:00:00.000Z",
};

const richTodo = {
  id: "todo-2",
  title: "Ship the migration",
  completed: false,
  priority: "high" as const,
  description: "Port the meta row",
  due_date: todayAtNoon,
  scheduled_at: todayAtNoon,
  expires_at: inThreeDays,
  labels: ["work"],
  project_id: "project-1",
  sub_todo_count: 2,
  subtasks: [{ id: "sub-1", completed: true, title: "Port the chips" }],
  vfs_path: "/workspace/gaia-tasks/todo-2/canvas.md",
  workflow_categories: ["gmail", "notion", "slack", "linear"],
  created_at: "2026-11-28T00:00:00.000Z",
};

const workflowTodo = {
  id: "todo-3",
  title: "Read the brief",
  completed: false,
  priority: "none" as const,
  due_date: null,
  created_at: "2026-11-28T00:00:00.000Z",
  workflow_categories: ["gmail", "notion", "slack", "linear"],
};

const project = {
  id: "project-1",
  name: "Migration",
  color: "#00bbff",
};

const scheduledLabelFor = (scheduledAt: string): string => {
  const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return new Intl.DateTimeFormat("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
    timeZone,
  }).format(new Date(scheduledAt));
};

it("todosQuery matches the React filters' query strings", () => {
  assert.strictEqual(todosQuery({}), "");
  assert.strictEqual(todosQuery({ completed: false }), "?completed=false");
  assert.strictEqual(todosQuery({ completed: true }), "?completed=true");
  assert.strictEqual(
    todosQuery({ dueToday: true, completed: false }),
    "?due_today=true&completed=false",
  );
  assert.strictEqual(
    todosQuery({ dueThisWeek: true, completed: false }),
    "?due_this_week=true&completed=false",
  );
  assert.strictEqual(
    todosQuery({ priority: "high", completed: false }),
    "?priority=high&completed=false",
  );
  assert.strictEqual(
    todosQuery({ label: "work", completed: false }),
    "?labels=work&completed=false",
  );
  assert.strictEqual(
    todosQuery({ projectId: "project 1", completed: false }),
    "?project_id=project+1&completed=false",
  );
});

it.effect("the page asks ListTodos for the route's filters", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(TodosPageNoDeps, {
      dueToday: true,
      completed: false,
    });
    story.given({ heights: {} }, { todos: [], projects: [] });

    const list = story.queryInfo.find((query) => query.name === "todos");
    assert.deepStrictEqual(list?.args, { dueToday: true, completed: false });
  }),
);

const ROUTE_FILTERS: readonly TodosFilters[] = [
  { completed: false },
  { completed: true },
  { dueToday: true, completed: false },
  { dueThisWeek: true, completed: false },
  { priority: "high", completed: false },
  { label: "work", completed: false },
  { projectId: "project-1", completed: false },
];

it.effect("every route's filters reach ListTodos unchanged", () =>
  Effect.forEach(
    ROUTE_FILTERS,
    (filters) =>
      Effect.gen(function* () {
        const story = yield* Story.make(TodosPageNoDeps, filters);
        story.given({ heights: {} }, { todos: [], projects: [] });

        const list = story.queryInfo.find((query) => query.name === "todos");
        assert.deepStrictEqual(list?.args, filters);
      }),
    { discard: true },
  ),
);

it.effect("ListTodos requests the exact path for its filters", () =>
  Effect.gen(function* () {
    const paths: string[] = [];
    const FakeApi = Layer.succeed(
      Api,
      Api.of({
        request: <A>(path: string): Effect.Effect<A, ApiError> =>
          Effect.sync(() => {
            paths.push(path);
            return { data: [] } as A;
          }),
      }),
    );

    const ListTodosWithFakeApi = ListTodos.layer.pipe(Layer.provide(FakeApi));

    for (const filters of ROUTE_FILTERS) {
      yield* Effect.gen(function* () {
        const list = yield* ListTodos;
        yield* list(filters);
      }).pipe(Effect.provide(ListTodosWithFakeApi));
    }

    assert.deepStrictEqual(paths, [
      "/todos?completed=false",
      "/todos?completed=true",
      "/todos?due_today=true&completed=false",
      "/todos?due_this_week=true&completed=false",
      "/todos?priority=high&completed=false",
      "/todos?labels=work&completed=false",
      "/todos?project_id=project-1&completed=false",
    ]);
  }).pipe(Effect.provide(Query.layer())),
);

it.effect("the listed row issues ToggleTodo", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(TodosPageNoDeps, { completed: false });
    story.given({ heights: {} }, { todos: [todo], projects: [] });

    story.send(TodosMessage.RequestedToggle({ id: todo.id, completed: true }));
    story.expectExact(ToggleTodo);
    story.resolve(ToggleTodo, TodosMessage.ToggledTodo());

    assert.deepStrictEqual(story.model, { heights: {} });
  }),
);

it.effect("a measured row is kept in the model", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(TodosPageNoDeps, { completed: false });
    story.given({ heights: {} }, { todos: [todo], projects: [] });

    story.send(
      TodosMessage.MeasuredRows({ heights: [{ id: todo.id, height: 72 }] }),
    );

    assert.deepStrictEqual(story.model, { heights: { [todo.id]: 72 } });
  }),
);

it.effect("unmeasured rows keep the React list's 42px stride", () =>
  Effect.gen(function* () {
    const other = { ...todo, id: "todo-4", title: "Brew coffee" };
    const scene = yield* HtmlScene.make(TodosPageNoDeps, { completed: false });
    scene.given({ heights: {} }, { todos: [todo, other], projects: [] });
    scene.expectMount(
      PublishTodosShell({ completedView: false, count: 2, projectName: null }),
    );
    scene.expectMount(MeasureTodoRows({ ids: [todo.id, other.id] }));

    scene
      .expect(
        Locator.attr(
          "style",
          "position:absolute;top:0;left:0;width:100%;transform:translateY(58px)",
        ),
      )
      .toExist();
  }),
);

it.effect("a measured height moves the rows below it", () =>
  Effect.gen(function* () {
    const other = { ...todo, id: "todo-4", title: "Brew coffee" };
    const scene = yield* HtmlScene.make(TodosPageNoDeps, { completed: false });
    scene.given(
      { heights: { [todo.id]: 72 } },
      { todos: [todo, other], projects: [] },
    );
    scene.expectMount(
      PublishTodosShell({ completedView: false, count: 2, projectName: null }),
    );
    scene.expectMount(MeasureTodoRows({ ids: [todo.id, other.id] }));

    scene
      .expect(
        Locator.attr(
          "style",
          "position:absolute;top:0;left:0;width:100%;transform:translateY(88px)",
        ),
      )
      .toExist();
  }),
);

it.effect("the list renders the task title and its checkbox", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(TodosPageNoDeps, { completed: false });
    scene.given({ heights: {} }, { todos: [todo], projects: [] });
    scene.expectMount(
      PublishTodosShell({ completedView: false, count: 1, projectName: null }),
    );
    scene.expectMount(MeasureTodoRows({ ids: [todo.id] }));

    scene.expect(Locator.text("Buy milk")).toExist();
    scene.click(HtmlLocator.role("checkbox", { name: "Toggle Buy milk" }));
    scene.expectExact(ToggleTodo);
    scene.resolve(ToggleTodo, TodosMessage.ToggledTodo());
  }),
);

it.effect("the row renders its description and every metadata chip", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(TodosPageNoDeps, { completed: false });
    scene.given({ heights: {} }, { todos: [richTodo], projects: [project] });
    scene.expectMount(
      PublishTodosShell({ completedView: false, count: 1, projectName: null }),
    );
    scene.expectMount(MeasureTodoRows({ ids: [richTodo.id] }));

    scene.expect(Locator.text("Port the meta row")).toExist();
    scene.expect(Locator.text("Today")).toExist();
    scene.expect(Locator.text(scheduledLabelFor(todayAtNoon))).toExist();
    scene.expect(Locator.text("Expires in 3 days")).toExist();
    scene.expect(Locator.text("Tracked")).toExist();
    scene.expect(Locator.text("2 sub-todos")).toExist();
    scene.expect(Locator.text("Migration")).toExist();
    scene.expect(Locator.text("Work")).toExist();
    scene.expect(Locator.text("High")).toExist();
    scene.expect(Locator.text("1/1 checklist")).toExist();
  }),
);

it.effect("a tracked todo hides its workflow category icons", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(TodosPageNoDeps, { completed: false });
    scene.given({ heights: {} }, { todos: [richTodo], projects: [project] });
    scene.expectMount(
      PublishTodosShell({ completedView: false, count: 1, projectName: null }),
    );
    scene.expectMount(MeasureTodoRows({ ids: [richTodo.id] }));

    // richTodo carries four categories, but is tracked, so the fan-out is
    // suppressed and the +1 badge with it.
    scene.expect(Locator.text("+1")).toBeAbsent();
  }),
);

it.effect("a workflow todo fans out three category icons and a +N badge", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(TodosPageNoDeps, { completed: false });
    scene.given({ heights: {} }, { todos: [workflowTodo], projects: [] });
    scene.expectMount(
      PublishTodosShell({ completedView: false, count: 1, projectName: null }),
    );
    scene.expectMount(MeasureTodoRows({ ids: [workflowTodo.id] }));

    scene.expect(Locator.text("+1")).toExist();
    scene.expect(Locator.attr("src", "/images/icons/gmail.webp")).toExist();
  }),
);

it("the shell count matches the header's rule for each view", () => {
  const rows = [
    { completed: false },
    { completed: true },
    { completed: false },
  ];

  assert.strictEqual(todosShellCount(rows, false), 2);
  assert.strictEqual(todosShellCount(rows, true), 3);
  assert.strictEqual(todosShellCount([], false), 0);
});

it("the shell bridge keeps the newest summary and clears only its owner", () => {
  publishTodosShellSummary({
    token: 9001,
    count: 3,
    projectName: "Launch",
  });
  assert.deepStrictEqual(getTodosShellSummary(), {
    token: 9001,
    count: 3,
    projectName: "Launch",
  });

  publishTodosShellSummary({
    token: 9002,
    count: 1,
    projectName: null,
  });
  clearTodosShellSummary(9001);
  assert.deepStrictEqual(getTodosShellSummary(), {
    token: 9002,
    count: 1,
    projectName: null,
  });

  clearTodosShellSummary(9002);
  assert.strictEqual(getTodosShellSummary(), null);
});

it.effect("the project route publishes its project name to the shell", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(TodosPageNoDeps, {
      projectId: project.id,
      completed: false,
    });
    scene.given({ heights: {} }, { todos: [richTodo], projects: [project] });

    scene.expectMount(
      PublishTodosShell({
        completedView: false,
        count: 1,
        projectName: project.name,
      }),
    );
    scene.expectMount(MeasureTodoRows({ ids: [richTodo.id] }));
  }),
);

it.effect("the empty filter renders the empty state", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(TodosPageNoDeps, { completed: true });
    scene.given({ heights: {} }, { todos: [], projects: [] });
    scene.expectMount(
      PublishTodosShell({ completedView: true, count: 0, projectName: null }),
    );

    scene.expect(Locator.text("No tasks found")).toExist();
    scene.expect(Locator.text("Create a new task to get started")).toExist();
  }),
);

import { Command, Component, Mount, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Queue, Schema, Stream } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Project, ProjectList, Todo, TodoList } from "../../domain/Todo";
import { Api, ApiError } from "../../services/Api";
import { CATEGORY_ALIASES, CATEGORY_ICONS, GLYPHS } from "./icons";
import { PublishTodosShell, todosShellCount } from "./todosShell";

/**
 * The Todos list, ported 1:1 from
 * apps/web/src/features/todo/components/TodoListPage.tsx, TodoList.tsx,
 * TodoItem.tsx, TodoItemMeta.tsx, TodoTitle.tsx and hooks/useTodoItem.ts.
 * Classes and DOM shape are copied from the rendered React page; the only
 * replacement is the HeroUI checkbox, rebuilt with the same classes and a
 * native input.
 *
 * Every Todos route renders this one page with a different filter: the seven
 * route pages pass the same `TodoFilters` their React branch gives the store,
 * so `todosQuery` emits the byte-identical query string the React pages send.
 */

/**
 * The filters the React routes hand to `useTodoData`. A field is absent when
 * the route does not set it; `completed: false` is explicit because the React
 * pages always set it.
 */
export const TodosFilters = Schema.Struct({
  completed: Schema.optional(Schema.Boolean),
  dueToday: Schema.optional(Schema.Boolean),
  dueThisWeek: Schema.optional(Schema.Boolean),
  priority: Schema.optional(Schema.Literals(["high", "medium", "low", "none"])),
  label: Schema.optional(Schema.String),
  projectId: Schema.optional(Schema.String),
});

export type TodosFilters = typeof TodosFilters.Type;

/**
 * The query string `buildQueryString` would produce for the same filters.
 * Key order matches the React pages' filter objects literal for literal:
 * `/todos` -> `?completed=false` (and `?project_id=...&priority=...&completed=...`
 * for its search params), today -> `?due_today=true&completed=false`,
 * upcoming -> `?due_this_week=true&completed=false`, priority ->
 * `?priority=high&completed=false`, label -> `?labels=work&completed=false`,
 * project -> `?project_id=...&completed=false`.
 */
export const todosQuery = (filters: TodosFilters): string => {
  const params = new URLSearchParams();

  // React's `/todos` page builds its filters in the order project, priority,
  // completed; the date routes put their date filter first. This order matches
  // every route byte for byte, including `/todos?project=x&priority=high`.
  if (filters.projectId !== undefined && filters.projectId !== "") {
    params.append("project_id", filters.projectId);
  }
  if (filters.priority !== undefined) {
    params.append("priority", filters.priority);
  }
  if (filters.dueToday === true) params.append("due_today", "true");
  if (filters.dueThisWeek === true) params.append("due_this_week", "true");
  if (filters.label !== undefined && filters.label !== "") {
    params.append("labels", filters.label);
  }
  if (filters.completed !== undefined) {
    params.append("completed", String(filters.completed));
  }

  const query = params.toString();
  return query === "" ? "" : `?${query}`;
};

/** Drops `undefined` fields so the query cache key is only what the route set. */
export const compactFilters = (filters: TodosFilters): TodosFilters => {
  const out: {
    -readonly [K in keyof TodosFilters]: TodosFilters[K];
  } = {};

  if (filters.completed !== undefined) out.completed = filters.completed;
  if (filters.dueToday !== undefined) out.dueToday = filters.dueToday;
  if (filters.dueThisWeek !== undefined) {
    out.dueThisWeek = filters.dueThisWeek;
  }
  if (filters.priority !== undefined) out.priority = filters.priority;
  if (filters.label !== undefined) out.label = filters.label;
  if (filters.projectId !== undefined) out.projectId = filters.projectId;

  return out;
};

export class ListTodos extends Query.Service<ListTodos>()("Todos/ListTodos", {
  args: TodosFilters,
  success: Schema.Array(Todo),
  error: ApiError,
  staleTime: "5 seconds",
}) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return (filters: TodosFilters) =>
        api
          .request(`/todos${todosQuery(filters)}`, { method: "GET" }, TodoList)
          .pipe(Effect.map((response) => response.data));
    }),
  );
}

/** The row's project chip; the React page reads the same list from its store. */
export class ListProjects extends Query.Service<ListProjects>()(
  "Todos/ListProjects",
  {
    success: Schema.Array(Project),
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

export const TodosMessage = UiSchema.TaggedEnum({
  RequestedToggle: { id: Schema.String, completed: Schema.Boolean },
  ToggledTodo: {},
  Failed: { message: Schema.String },
  /** Row heights read from the DOM; the list positions rows from them. */
  MeasuredRows: {
    heights: Schema.Array(
      Schema.Struct({ id: Schema.String, height: Schema.Number }),
    ),
  },
});

type TodosH = H<typeof TodosMessage.Type>;

export class ToggleTodo extends Command.Service<ToggleTodo>()(
  "Todos/ToggleTodo",
  {
    args: { id: Schema.String, completed: Schema.Boolean },
    success: TodosMessage,
    // Every filter's list can hold the todo, so every entry is refetched.
    invalidates: () => [ListTodos],
    optimistic: ({ id, completed }) => [
      ListTodos.patchAll((todos) =>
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
              onSuccess: () => TodosMessage.ToggledTodo(),
              onFailure: (error) =>
                TodosMessage.Failed({ message: error.message }),
            }),
          );
    }),
  );
}

// ---------------------------------------------------------------------------
// Row measurement
// ---------------------------------------------------------------------------
//
// The React list virtualizes: it measures each row and positions the next one
// from the result. The old port copied the virtualizer's 42px estimate, which
// overlaps as soon as a row carries a description or metadata chips. This
// mount measures the rendered rows and reports their heights; the Model keeps
// them and the view stacks rows from the real numbers. A row the model has not
// measured yet falls back to the estimate, so the first paint is unchanged.
const ROW_FALLBACK_HEIGHT = 42;
const LIST_PADDING = 16;

export const TodoRowHeight = Schema.Struct({
  id: Schema.String,
  height: Schema.Number,
});

export type TodoRowHeight = typeof TodoRowHeight.Type;

const readRowHeights = (node: HTMLElement): readonly TodoRowHeight[] =>
  Array.from(node.children).flatMap((child) => {
    const element = child as HTMLElement;
    const id = element.getAttribute("data-row-id");
    if (id === null) return [];
    return [{ id, height: element.getBoundingClientRect().height }];
  });

/**
 * Reports the row heights whenever they change: once when the rows commit and
 * again when a row reflows (a narrower window wraps a title). `ids` is the
 * list's identity, so a toggle or a filter change restarts the measurement.
 */
export const MeasureTodoRows = Mount.makeStream(
  "Todos/MeasureTodoRows",
  { args: { ids: Schema.Array(Schema.String) } },
  (node: HTMLElement, _args, changes) =>
    Stream.callback<readonly TodoRowHeight[]>((queue) => {
      let last = "";

      const emit = () => {
        const rows = readRowHeights(node);
        const key = rows.map((row) => `${row.id}:${row.height}`).join("|");
        if (key === last) return;
        last = key;
        Queue.offerUnsafe(queue, rows);
      };

      return Effect.gen(function* () {
        // Without ResizeObserver the mount still measures once; only the
        // reflow updates are lost.
        const observer =
          typeof ResizeObserver === "undefined"
            ? null
            : new ResizeObserver(() => emit());

        const observe = () => {
          if (observer === null) return;
          observer.disconnect();
          for (const child of Array.from(node.children)) {
            observer.observe(child);
          }
        };

        yield* Effect.acquireRelease(
          Effect.sync(() => {
            observe();
            return observer;
          }),
          (observer) => Effect.sync(() => observer?.disconnect()),
        );

        emit();

        yield* Stream.runForEach(changes, () =>
          Effect.sync(() => {
            observe();
            emit();
          }),
        ).pipe(Effect.forkScoped);
      });
    }),
);

type TodoLayout = ReadonlyArray<{
  readonly todo: Todo;
  readonly top: number;
  readonly height: number;
}>;

const layoutRows = (
  todos: readonly Todo[],
  heights: Readonly<Record<string, number>>,
): { readonly rows: TodoLayout; readonly height: number } => {
  let top = LIST_PADDING;
  const rows = todos.map((todo) => {
    const height = heights[todo.id] ?? ROW_FALLBACK_HEIGHT;
    const row = { todo, top, height };
    top += height;
    return row;
  });
  return { rows, height: top + LIST_PADDING };
};

// ---------------------------------------------------------------------------
// Row
// ---------------------------------------------------------------------------

const PRIORITY_RING: Record<Todo["priority"], string> = {
  high: "border-red-500",
  medium: "border-yellow-500",
  low: "border-blue-500",
  none: "border-zinc-500",
};

const PRIORITY_CHIP: Record<Todo["priority"], string | null> = {
  high: "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap h-6 text-tiny rounded-small px-2 text-red-400 bg-red-400/10",
  medium:
    "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap h-6 text-tiny rounded-small px-2 text-yellow-400 bg-yellow-400/10",
  low: "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap h-6 text-tiny rounded-small px-2 text-blue-400 bg-blue-400/10",
  none: null,
};

// HeroUI `Chip` size="sm" radius="sm" variant="flat". The class strings are
// the merged output of the chip theme and each caller's className, so the DOM
// keeps the chip's own server-and-client classes exactly.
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

const CHECKBOX_BASE =
  "relative inline-flex items-center justify-center shrink-0 overflow-hidden before:content-[''] before:absolute before:inset-0 before:border-solid before:border-2 before:box-border before:border-default after:content-[''] after:absolute after:inset-0 after:scale-50 after:opacity-0 after:origin-center group-data-[selected=true]:after:scale-100 group-data-[selected=true]:after:opacity-100 group-data-[hover=true]:before:bg-default-100 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background after:bg-default after:text-default-foreground text-default-foreground w-5 h-5 me-2 rounded-full before:rounded-full after:rounded-full before:transition-colors group-data-[pressed=true]:scale-95 transition-transform after:transition-transform-opacity after:!ease-linear after:!duration-200 motion-reduce:transition-none";

const glyph = (
  h: TodosH,
  name: string,
  className: string | undefined,
  width: number,
  height: number,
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

const checkIcon = (h: TodosH) =>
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

const chevron = (h: TodosH) =>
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
    .children(h.path.attr("d", "m9 18 6-6-6-6"));

const chip = (
  h: TodosH,
  className: string,
  icon: ReturnType<typeof glyph>,
  label: string,
  color?: string | undefined,
) =>
  h.div
    .class(className)
    .style({ color })
    .children(icon, h.span.class(CHIP_CONTENT).children(label));

const capitalize = (value: string) =>
  value.charAt(0).toUpperCase() + value.slice(1);

// Copied from apps/web/src/utils/date/dateUtils.ts.
const formatDate = (dateString: string) => {
  const date = new Date(dateString);
  const today = new Date();
  const tomorrow = new Date(today);
  tomorrow.setDate(today.getDate() + 1);

  if (date.toDateString() === today.toDateString()) {
    return "Today";
  }
  if (date.toDateString() === tomorrow.toDateString()) {
    return "Tomorrow";
  }
  return date.toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
  });
};

const isToday = (dueDate: string, completed: boolean): boolean => {
  if (completed) return false;
  const d = new Date(dueDate);
  const now = new Date();
  return (
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate()
  );
};

const isOverdue = (dueDate: string, completed: boolean): boolean =>
  new Date(dueDate) < new Date() && !completed;

const browserTimezone = (): string => {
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

const scheduledLabel = (scheduledAt: string): string => {
  const timeZone = browserTimezone();
  let formatter = scheduledLabelFormatters.get(timeZone);
  if (formatter === undefined) {
    formatter = new Intl.DateTimeFormat("en-US", {
      weekday: "short",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      hour12: true,
      timeZone,
    });
    scheduledLabelFormatters.set(timeZone, formatter);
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
const expiresLabel = (expiresAt: string): string =>
  formatDistance(new Date(expiresAt), new Date());

const isTrackedTodo = (todo: Todo): boolean => (todo.vfs_path ?? "") !== "";

const todoHasMeta = (todo: Todo): boolean => {
  const labels = todo.labels ?? [];
  return (
    todo.priority !== "none" ||
    !!todo.due_date ||
    !!todo.scheduled_at ||
    !!todo.expires_at ||
    isTrackedTodo(todo) ||
    (todo.sub_todo_count ?? 0) > 0 ||
    labels.length > 0
  );
};

const normalizeCategory = (name: string): string =>
  name
    .toLowerCase()
    .trim()
    .replace(/[\s-]+/g, "_")
    .replace(/_+/g, "_")
    .replace(/(?:^_|_$)/g, "");

/**
 * `getToolCategoryIcon` from apps/web/src/features/chat/utils/toolIcons.tsx:
 * a bundled logo or a GAIA glyph on a rounded tile, and nothing for a
 * category the shared config does not know.
 */
const categoryIcon = (h: TodosH, category: string) => {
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
          22,
          22,
        )
      : h.img
          .attr("alt", `${category} Icon`)
          .attr("src", image)
          .attr("width", image.toLowerCase().endsWith(".svg") ? "22" : "66")
          .attr("height", image.toLowerCase().endsWith(".svg") ? "22" : "66")
          .style(
            image.toLowerCase().endsWith(".svg")
              ? {}
              : { width: "22px", height: "22px" },
          )
          .class("aspect-square rounded-[18%] object-contain");

  return h.div
    .class("relative rounded-lg p-1")
    .children(
      h.div.class(`absolute inset-0 rounded-lg ${config.bg}`),
      h.div.class("relative").children(inner),
    );
};

const WorkflowCategoryIcons = (h: TodosH, categories: readonly string[]) =>
  h.div.class("flex min-h-8 items-center -space-x-1.5 self-center").children(
    categories.slice(0, 3).map((category, index) => {
      const icon = categoryIcon(h, category);
      if (icon === null) return null;
      return h.div
        .key(category)
        .class("relative flex min-w-7 items-center justify-center")
        .style({
          rotate:
            categories.length > 1
              ? index % 2 === 0
                ? "8deg"
                : "-8deg"
              : "0deg",
          zIndex: String(index),
        })
        .children(icon);
    }),
    categories.length > 3
      ? h.div
          .class(
            "z-0 flex size-[28px] min-h-[28px] min-w-[28px] items-center justify-center rounded-lg bg-zinc-700/60 text-xs text-foreground-500",
          )
          .children(`+${categories.length - 3}`)
      : null,
  );

const TodoItemMeta = (h: TodosH, todo: Todo, project: Project | undefined) => {
  if (!todoHasMeta(todo)) return null;

  const labels = todo.labels ?? [];
  const subTodoCount = todo.sub_todo_count ?? 0;
  const subtasks = todo.subtasks ?? [];
  const completedSubtasks = subtasks.filter(
    (subtask) => subtask.completed,
  ).length;

  const due = todo.due_date ? todo.due_date : null;
  const scheduledAt = todo.scheduled_at ? todo.scheduled_at : null;
  const expiresAt = todo.expires_at ? todo.expires_at : null;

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
            scheduledLabel(scheduledAt),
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
      isTrackedTodo(todo)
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

// Copied from TodoTitle.tsx: split a title on URLs so each one renders as a
// link preview instead of plain text.
interface TitleSegment {
  readonly type: "text" | "url";
  readonly value: string;
  readonly start: number;
}

const parseTitle = (title: string): readonly TitleSegment[] => {
  // New instance each call, so a shared lastIndex never leaks between renders.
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

const linkPreview = (h: TodosH, href: string) => {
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

const TodoTitleView = (h: TodosH, title: string) => {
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

const TodoRow = (h: TodosH, todo: Todo, project: Project | undefined) => {
  const checkboxClass = `${CHECKBOX_BASE} mt-1 ${
    todo.completed
      ? ""
      : `${PRIORITY_RING[todo.priority]} border-dashed! border-1 before:border-0! bg-zinc-900`
  }`;

  const description = todo.description;
  const categories = todo.workflow_categories ?? [];
  const tracked = isTrackedTodo(todo);

  return h.div
    .key(todo.id)
    .class(
      `pointer-events-auto relative w-full rounded-xl p-2 pl-3 mb-0 group hover:bg-zinc-800/50 ${
        todo.completed ? "opacity-30" : ""
      }`,
    )
    .children(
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
                    TodosMessage.RequestedToggle({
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
            TodoItemMeta(h, todo, project),
          ),
          !tracked && categories.length > 0
            ? WorkflowCategoryIcons(h, categories)
            : null,
          h.div
            .class(
              "flex h-full min-h-full justify-center items-center self-center group-hover:opacity-100 opacity-0 transition",
            )
            .children(chevron(h)),
        ),
    );
};

const TodosModel = Schema.Struct({
  heights: Schema.Record(Schema.String, Schema.Number),
});

export type TodosModel = typeof TodosModel.Type;

const TodosPageDef = Html.component({
  name: "TodosPage",
  props: TodosFilters,
  model: TodosModel,
  message: TodosMessage,
  queries: {
    todos: { query: ListTodos, args: ($) => compactFilters($.props) },
    projects: { query: ListProjects, args: () => ({}) },
  },
});

export const TodosPageNoDeps = TodosPageDef.make({
  init: () => ({ heights: {} }),

  update: {
    RequestedToggle: ($, { id, completed }) =>
      $.run(ToggleTodo.make({ id, completed })),
    ToggledTodo: ($) => $.model,
    Failed: ($) => $.model,
    MeasuredRows: ($, { heights }) =>
      $.evolve({
        heights: {
          ...$.model.heights,
          ...Object.fromEntries(heights.map((row) => [row.id, row.height])),
        },
      }),
  },

  view: (h, model) => {
    const shellTodos = AsyncResult.getOrElse(h.queries.todos, () => []);
    const shellProjects = AsyncResult.getOrElse(h.queries.projects, () => []);
    const shellProject = h.props.projectId
      ? shellProjects.find((project) => project.id === h.props.projectId)
      : undefined;
    const completedView = h.props.completed === true;

    return h.div
      .class("flex h-full min-h-full w-full flex-col")
      .onMount(
        PublishTodosShell({
          completedView,
          count: todosShellCount(shellTodos, completedView),
          projectName: shellProject?.name ?? null,
        }),
      )
      .children(
        h.div.class("w-full flex-1 overflow-y-auto px-4").children(
          AsyncResult.match(h.queries.todos, {
            onInitial: () =>
              h.div
                .class("flex h-64 items-center justify-center")
                .children(
                  h.p.class("text-sm text-zinc-500").children("Loading tasks…"),
                ),
            onFailure: () =>
              h.div
                .class(
                  "flex h-64 flex-col items-center justify-center gap-3 px-4",
                )
                .children(
                  h.p
                    .class("text-base text-zinc-300")
                    .children("Couldn't load tasks"),
                  h.p
                    .class("text-sm text-zinc-500")
                    .children("Refresh the page to try again."),
                ),
            onSuccess: ({ value }) => {
              const sorted = [...value].sort(
                (a, b) => Number(a.completed) - Number(b.completed),
              );

              if (sorted.length === 0) {
                return h.div
                  .class(
                    "flex h-64 flex-col items-center justify-center text-foreground-500 sm:min-w-5xl",
                  )
                  .children(
                    h.p.class("mb-2 text-lg").children("No tasks found"),
                    h.p
                      .class("text-sm")
                      .children("Create a new task to get started"),
                  );
              }

              const projects = AsyncResult.getOrElse(
                h.queries.projects,
                () => [],
              );
              const projectById = new Map(
                projects.map((project) => [project.id, project]),
              );
              const layout = layoutRows(sorted, model.heights);

              return h.div.class("flex w-full justify-center").children(
                h.div
                  .style({
                    height: `${layout.height}px`,
                    position: "relative",
                    width: "100%",
                  })
                  .onMount(
                    MeasureTodoRows({
                      ids: sorted.map((todo) => todo.id),
                    }).pipe(
                      Mount.map((rows) =>
                        TodosMessage.MeasuredRows({ heights: [...rows] }),
                      ),
                    ),
                  )
                  .children(
                    layout.rows.map((row, index) =>
                      h.div
                        .key(row.todo.id)
                        .attr("data-index", String(index))
                        .attr("data-row-id", row.todo.id)
                        .style({
                          position: "absolute",
                          top: "0",
                          left: "0",
                          width: "100%",
                          transform: `translateY(${row.top}px)`,
                        })
                        .children(
                          TodoRow(
                            h,
                            row.todo,
                            projectById.get(row.todo.project_id ?? ""),
                          ),
                        ),
                    ),
                  ),
              );
            },
          }),
        ),
      );
  },
});

export const TodosPage = TodosPageNoDeps.pipe(
  Component.provide([ListTodos.layer, ListProjects.layer, ToggleTodo.layer]),
);

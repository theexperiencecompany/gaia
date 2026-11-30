import type { Project, Todo } from "../../domain/Todo";
import type { DashboardH } from "./dashboard.types";
import { DashboardMessage } from "./dashboard.types";
import { BaseCard } from "./dashboardCards";
import {
  expiresLabel,
  formatDate,
  isOverdue,
  isToday,
  scheduledLabel,
} from "./dashboardData";
import {
  CHECKBOX_BASE,
  CHECKBOX_COLOR,
  CHIP_DANGER,
  CHIP_DEFAULT,
  CHIP_ICON,
  CHIP_PLAIN,
  CHIP_PRIMARY,
  CHIP_SUCCESS,
  CHIP_TRACKED,
  CHIP_WARNING,
  capitalize,
  checkIcon,
  chevronRight,
  chip,
  glyph,
  PRIORITY_CHIP,
  PRIORITY_RING,
} from "./dashboardUi";
import { CATEGORY_ALIASES, CATEGORY_ICONS } from "./icons";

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

export const WorkflowCategoryIcons = (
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

export const InboxTodosCard = (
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

import {
  Box,
  Heading,
  IntegrationIcon,
  Paragraph,
  Press,
  TodoCheckbox,
} from "@card-kit";
import { useIntegrationLookup } from "@card-kit/app";
import { isTrackedTodo } from "../todos/tracked";
import type { Priority, Project, Todo, TodoUpdate } from "../types";
import { FIXED_LOCALE, formatDate } from "../utils/dateUtils";
import { ChevronRight } from "./brand-icons";
import { TodoRowMeta } from "./TodoRowMeta";
import { TodoTitle } from "./TodoTitle";

export interface TodoRowProps {
  todo: Todo;
  projects: Pick<Project, "id" | "name" | "color">[];
  isSelected?: boolean;
  onUpdate: (todoId: string, updates: TodoUpdate) => void;
  onClick?: (todo: Todo) => void;
  timezone?: string;
  className?: string;
}

const MAX_CATEGORY_ICONS = 3;

const tilt = (index: number) => (index % 2 === 0 ? "8deg" : "-8deg");

/** The apps a todo's workflow uses, fanned out on the row's right edge. */
function WorkflowCategoryIcons({
  categories,
}: Readonly<{ categories: string[] }>) {
  const { getIntegrationIconUrl } = useIntegrationLookup();
  return (
    <Box className="flex min-h-8 items-center -space-x-1.5 self-center">
      {categories.slice(0, MAX_CATEGORY_ICONS).map((category, index) => (
        <Box
          key={category}
          className="relative flex min-w-7 items-center justify-center"
          style={{
            transform: `rotate(${categories.length > 1 ? tilt(index) : "0deg"})`,
            zIndex: index,
          }}
        >
          <IntegrationIcon
            integrationId={category}
            iconUrl={getIntegrationIconUrl(category)}
            size={22}
            showBackground
          />
        </Box>
      ))}
      {categories.length > MAX_CATEGORY_ICONS && (
        <Box className="z-0 flex size-[28px] min-h-[28px] min-w-[28px] items-center justify-center rounded-lg bg-zinc-700/60 text-xs text-zinc-400">
          +{categories.length - MAX_CATEGORY_ICONS}
        </Box>
      )}
    </Box>
  );
}

function scheduledLabel(todo: Todo, timezone?: string): string | undefined {
  if (!todo.scheduled_at) return undefined;
  return formatDate(todo.scheduled_at, "dayTime", {
    locale: FIXED_LOCALE,
    timeZone:
      timezone?.trim() || Intl.DateTimeFormat().resolvedOptions().timeZone,
  });
}

/** Whether an open todo is past due or due today, on the clock of the device showing it. */
function dueState({ due_date, completed }: Todo) {
  if (!due_date || completed) return { isOverdue: false, isToday: false };
  const due = new Date(due_date);
  const now = new Date();
  return {
    isOverdue: due < now,
    isToday: due.toDateString() === now.toDateString(),
  };
}

export function TodoRow({
  todo,
  projects,
  isSelected = false,
  onUpdate,
  onClick,
  timezone,
  className = "",
}: Readonly<TodoRowProps>) {
  const categories = isTrackedTodo(todo)
    ? []
    : (todo.workflow_categories ?? []);
  const look = isSelected ? "bg-zinc-800/50" : "hover:bg-zinc-800/50";

  return (
    <Box
      className={`group pointer-events-auto relative mb-0 w-full rounded-xl p-2 pl-3 ${look} ${todo.completed ? "opacity-30" : ""} ${className}`}
    >
      <Press
        aria-label={`Open todo ${todo.title}`}
        className="absolute inset-0 z-10 rounded-xl"
        onPress={() => onClick?.(todo)}
      />
      <Box
        className="relative z-20 flex items-start gap-2"
        style={{ pointerEvents: "none" }}
      >
        <Box style={{ pointerEvents: "auto" }}>
          <TodoCheckbox
            label={`Mark ${todo.title} complete`}
            completed={todo.completed}
            priority={todo.priority as Priority}
            size="md"
            className="mt-0.5"
            onChange={(completed) => onUpdate(todo.id, { completed })}
          />
        </Box>

        <Box className="min-w-0 flex-1">
          <Heading
            className={`line-clamp-2 text-base font-normal ${todo.completed ? "text-zinc-500 line-through" : ""}`}
          >
            <TodoTitle title={todo.title} />
          </Heading>
          {todo.description && (
            <Paragraph className="mt-1 line-clamp-1 text-xs text-zinc-500">
              {todo.description}
            </Paragraph>
          )}
          <TodoRowMeta
            todo={todo}
            project={projects.find((p) => p.id === todo.project_id)}
            scheduledLabel={scheduledLabel(todo, timezone)}
            {...dueState(todo)}
          />
        </Box>

        {categories.length > 0 && (
          <WorkflowCategoryIcons categories={categories} />
        )}

        <Box className="flex items-center justify-center self-center opacity-0 transition group-hover:opacity-100">
          <ChevronRight width={20} height={20} className="text-zinc-400" />
        </Box>
      </Box>
    </Box>
  );
}

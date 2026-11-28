import { EffectTodosBranch } from "@/components/effect/EffectTodosBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import TodoListPage from "@/features/todo/components/TodoListPage";
import { Priority, type TodoFilters } from "@/types/features/todoTypes";

interface TodosPageProps {
  searchParams: Promise<{
    project?: string;
    priority?: string;
    completed?: string;
    effect?: string;
  }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export default async function TodosPage({
  searchParams,
}: Readonly<TodosPageProps>) {
  const { project, priority, completed, effect } = await searchParams;

  const isCompleted = completed === "true";
  const parsedPriority =
    priority !== undefined &&
    Object.values(Priority).includes(priority as Priority)
      ? (priority as Priority)
      : undefined;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectTodosBranch
        apiBaseUrl={API_BASE_URL}
        filters={{
          completed: isCompleted,
          ...(project !== undefined ? { projectId: project } : {}),
          ...(parsedPriority !== undefined ? { priority: parsedPriority } : {}),
        }}
      />
    );
  }

  const filters: TodoFilters = {};

  if (project) {
    filters.project_id = project;
  }

  if (parsedPriority !== undefined) {
    filters.priority = parsedPriority;
  }

  filters.completed = isCompleted;

  return <TodoListPage filters={filters} />;
}

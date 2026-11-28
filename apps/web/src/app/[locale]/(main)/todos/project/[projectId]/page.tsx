import { EffectTodosBranch } from "@/components/effect/EffectTodosBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import TodoListPage from "@/features/todo/components/TodoListPage";

interface ProjectTodosPageProps {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export default async function ProjectTodosPage({
  params,
  searchParams,
}: Readonly<ProjectTodosPageProps>) {
  const { projectId } = await params;
  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectTodosBranch
        apiBaseUrl={API_BASE_URL}
        filters={{ projectId, completed: false }}
      />
    );
  }

  return <TodoListPage filters={{ project_id: projectId, completed: false }} />;
}

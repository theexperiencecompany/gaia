import { EffectTodosBranch } from "@/components/effect/EffectTodosBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import TodoListPage from "@/features/todo/components/TodoListPage";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface CompletedTodosPageProps {
  searchParams: Promise<{ effect?: string }>;
}

export default async function CompletedTodosPage({
  searchParams,
}: Readonly<CompletedTodosPageProps>) {
  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectTodosBranch
        apiBaseUrl={API_BASE_URL}
        filters={{ completed: true }}
      />
    );
  }

  return <TodoListPage filters={{ completed: true }} />;
}

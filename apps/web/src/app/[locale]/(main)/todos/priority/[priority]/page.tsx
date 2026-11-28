import { notFound } from "next/navigation";
import { EffectTodosBranch } from "@/components/effect/EffectTodosBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import TodoListPage from "@/features/todo/components/TodoListPage";
import { Priority } from "@/types/features/todoTypes";

interface PriorityTodosPageProps {
  params: Promise<{ priority: string }>;
  searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export default async function PriorityTodosPage({
  params,
  searchParams,
}: Readonly<PriorityTodosPageProps>) {
  const { priority } = await params;
  const { effect } = await searchParams;
  const parsedPriority = priority as Priority;

  if (!Object.values(Priority).includes(parsedPriority)) {
    notFound();
  }

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectTodosBranch
        apiBaseUrl={API_BASE_URL}
        filters={{ priority: parsedPriority, completed: false }}
      />
    );
  }

  return (
    <TodoListPage filters={{ priority: parsedPriority, completed: false }} />
  );
}

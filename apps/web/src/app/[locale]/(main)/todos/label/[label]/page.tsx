import { EffectTodosBranch } from "@/components/effect/EffectTodosBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import TodoListPage from "@/features/todo/components/TodoListPage";

interface LabelTodosPageProps {
  params: Promise<{ label: string }>;
  searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export default async function LabelTodosPage({
  params,
  searchParams,
}: Readonly<LabelTodosPageProps>) {
  // params.label is already decoded by the App Router; decoding again would
  // throw on labels containing a literal "%" (e.g. "100%").
  const { label } = await params;
  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectTodosBranch
        apiBaseUrl={API_BASE_URL}
        filters={{ label, completed: false }}
      />
    );
  }

  return <TodoListPage filters={{ labels: [label], completed: false }} />;
}

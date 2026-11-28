import { EffectTodosBranch } from "@/components/effect/EffectTodosBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import TodayTodosFallback from "./TodayTodosFallback";

interface TodayTodosPageProps {
  searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export default async function TodayTodosPage({
  searchParams,
}: Readonly<TodayTodosPageProps>) {
  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectTodosBranch
        apiBaseUrl={API_BASE_URL}
        filters={{ dueToday: true, completed: false }}
      />
    );
  }

  return <TodayTodosFallback />;
}

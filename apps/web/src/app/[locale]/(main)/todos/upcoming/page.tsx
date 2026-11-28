import { EffectTodosBranch } from "@/components/effect/EffectTodosBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import UpcomingTodosFallback from "./UpcomingTodosFallback";

interface UpcomingTodosPageProps {
  searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export default async function UpcomingTodosPage({
  searchParams,
}: Readonly<UpcomingTodosPageProps>) {
  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectTodosBranch
        apiBaseUrl={API_BASE_URL}
        filters={{ dueThisWeek: true, completed: false }}
      />
    );
  }

  return <UpcomingTodosFallback />;
}

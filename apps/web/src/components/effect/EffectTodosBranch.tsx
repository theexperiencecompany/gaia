"use client";

import type { TodosFilters } from "@heygaia/effect-ui/pages/todos/TodosPage";
import dynamic from "next/dynamic";

/** Loads the Effect UI chunk only when the ?effect=1 branch renders. */
const EffectTodosPage = dynamic(
  () =>
    import("./pages/EffectTodosPage").then((module) => module.EffectTodosPage),
  { ssr: false, loading: () => null },
);

export function EffectTodosBranch({
  apiBaseUrl,
  filters,
}: {
  apiBaseUrl: string;
  filters: TodosFilters;
}) {
  return <EffectTodosPage apiBaseUrl={apiBaseUrl} filters={filters} />;
}

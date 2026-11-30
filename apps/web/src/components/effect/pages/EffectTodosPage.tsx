"use client";

import type { TodosFilters } from "@heygaia/effect-ui/pages/todos/TodosPage";
import { TodosPage } from "@heygaia/effect-ui/pages/todos/TodosPage";
import { useMemo } from "react";
import { EffectHydrateRoot } from "@/components/effect/EffectHydrateRoot";

/** Client boundary for the server-rendered Todos page. */
export function EffectTodosPage({
  apiBaseUrl,
  filters,
  html,
  state,
}: {
  apiBaseUrl: string;
  filters: TodosFilters;
  html: string;
  state: string;
}) {
  // Hydration requires the same props the server rendered with; a new object
  // identity would remount the root and refetch the list.
  const filtersKey = JSON.stringify(filters);
  const props = useMemo(
    () => JSON.parse(filtersKey) as TodosFilters,
    [filtersKey],
  );

  return (
    <EffectHydrateRoot
      component={TodosPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
      html={html}
      state={state}
    />
  );
}

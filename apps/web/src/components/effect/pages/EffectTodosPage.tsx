"use client";

import type { TodosFilters } from "@heygaia/effect-ui/pages/todos/TodosPage";
import { TodosPage } from "@heygaia/effect-ui/pages/todos/TodosPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectTodosPage({
  apiBaseUrl,
  filters,
}: {
  apiBaseUrl: string;
  filters: TodosFilters;
}) {
  // EffectRoot remounts the root when `props` changes identity, which would
  // refetch the list. One props object per distinct filter set.
  const filtersKey = JSON.stringify(filters);
  const props = useMemo(
    () => JSON.parse(filtersKey) as TodosFilters,
    [filtersKey],
  );

  return (
    <EffectRoot component={TodosPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}

import type { TodosFilters } from "@heygaia/effect-ui/pages/todos/TodosPage";
import { TodosPage } from "@heygaia/effect-ui/pages/todos/TodosPage";
import { EffectTodosPage } from "./pages/EffectTodosPage";
import { renderEffectPage } from "./server/renderEffectPage";

/**
 * Server branch for the Todos routes: renders the Effect page with the
 * caller's cookies, then hands the markup and state to the client boundary
 * that hydrates it. The React branch is untouched.
 */
export async function EffectTodosBranch({
  apiBaseUrl,
  filters,
}: {
  apiBaseUrl: string;
  filters: TodosFilters;
}) {
  const { html, state } = await renderEffectPage(TodosPage, filters, {
    apiBaseUrl,
  });

  return (
    <EffectTodosPage
      apiBaseUrl={apiBaseUrl}
      filters={filters}
      html={html}
      state={state}
    />
  );
}

import { Route } from "@effect/ui";

/**
 * The routes this host serves. One route per migrated page; the React app keeps
 * the rest until the cutover. The catch-all answers 404 through `layerHttp`.
 */
export const AppRoute = Route.union({
  Todos: Route.make("/todos"),
  NotFound: Route.make("/*"),
});

export type AppRoute = typeof AppRoute.Type;

export const todosUrl = AppRoute.print(AppRoute.Todos());

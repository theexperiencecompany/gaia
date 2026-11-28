import { Head, Router, UiSchema } from "@effect/ui";
import { Html, HtmlHead } from "@effect/ui/html";
import { TodosPage } from "@heygaia/effect-ui/pages/todos/TodosPage";
import { Schema } from "effect";
import { AppRoute, todosUrl } from "./routes.ts";

const AppMessage = UiSchema.TaggedEnum({
  ChangedRoute: { route: AppRoute },
});

/**
 * The host shell and the route table. It renders one migrated page today; the
 * React host keeps the navigation, auth and i18n chrome during the migration,
 * so this shell stays deliberately plain.
 */
const AppDef = Html.component({
  name: "App",
  props: Schema.Struct({ route: AppRoute }),
  model: Schema.Struct({ route: AppRoute }),
  message: AppMessage,
});

const NotFoundView = AppDef.fragment((h, route: AppRoute) =>
  h.main
    .class(
      "flex min-h-svh flex-col items-center justify-center gap-4 px-6 text-center",
    )
    .children(
      h.h1.class("text-3xl font-semibold").children("404"),
      h.p
        .class("text-zinc-400")
        .children(`No Effect UI page for ${AppRoute.printPath(route)}.`),
      h.a
        .attrs({ href: todosUrl })
        .class("text-sm underline underline-offset-4")
        .children("Go to Todos"),
    ),
);

export const App = AppDef.make({
  init: ($) => ({ route: $.props.route }),

  update: {
    ChangedRoute: (_, { route }) => ({ route }),
  },

  subscriptions: ({ model }) => [
    Router.subscription(AppRoute, model.route, (route) =>
      AppMessage.ChangedRoute({ route }),
    ),
  ],

  // `index.html` owns `lang`, so a single attribute reaches the document.
  head: ({ model }) => [
    Head.title(
      model.route._tag === "Todos" ? "Todos | GAIA" : "Not Found | GAIA",
    ),
    HtmlHead.meta({ name: "color-scheme", content: "dark" }),
  ],

  view: (h, model) =>
    h.div.class("flex min-h-svh flex-col bg-black text-zinc-100").children(
      h.header
        .class(
          "flex h-14 shrink-0 items-center justify-between border-b border-zinc-800 px-6",
        )
        .children(
          h.a
            .attrs({ href: todosUrl })
            .class("text-sm font-medium tracking-tight")
            .children("GAIA"),
          h.span.class("text-xs text-zinc-500").children("Effect UI host"),
        ),
      h.main
        .attrs({ id: "main" })
        .class("flex-1")
        .children(
          model.route._tag === "Todos"
            ? TodosPage(h, { props: { completed: false } })
            : NotFoundView(h, model.route),
        ),
    ),
});

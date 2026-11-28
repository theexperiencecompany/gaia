import { Router } from "@effect/ui";
import { BrowserHost, BrowserRouter } from "@effect/ui/html";
import { ApiLive } from "@heygaia/effect-ui/services/Api";
import { Effect, Layer } from "effect";
import { App } from "./App.ts";
import { apiBaseUrl } from "./config.ts";
import { AppRoute } from "./routes.ts";
import "./styles.css";

/**
 * The Vite host mounts the same Effect UI root the Next bridge uses. This is
 * the client-only cutover skeleton; server rendering is a later step because
 * `HtmlServerVite` currently requires Vite 8 while the repo pins Vite 7.
 */
const Main = BrowserHost.mount(
  App,
  Router.props(AppRoute),
  document.getElementById("app")!,
).pipe(
  Layer.provide([
    BrowserRouter.layer({ routes: AppRoute }),
    ApiLive(apiBaseUrl),
  ]),
);

Layer.launch(Main).pipe(Effect.runFork);

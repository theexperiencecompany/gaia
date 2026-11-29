"use client";

import type { Component } from "@effect/ui";
import { BrowserHost } from "@effect/ui/html";
import { ApiLive } from "@heygaia/effect-ui/services/Api";
import { Effect, Fiber, Layer } from "effect";
import { useEffect, useRef } from "react";

/**
 * Mounts one Effect UI root per Next route. One root, not one per widget:
 * each root owns its query cache, so multiple mounts would duplicate fetches.
 *
 * Next keeps routing, auth, locale, and metadata during the migration. This
 * bridge is the only React code a ported route needs.
 */
export function EffectRoot<C extends Component.Any>({
  component,
  props,
  apiBaseUrl,
}: {
  readonly component: C;
  readonly props: Component.Props<C>;
  readonly apiBaseUrl: string;
}) {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const outer = host.current;
    if (!outer) return;

    // React StrictMode runs setup -> cleanup -> setup. A fresh container per
    // run plus a synchronous clear keeps the second root from appending beside
    // the first while its interrupt settles.
    const container = document.createElement("div");
    container.className = "contents";
    outer.replaceChildren(container);

    // BrowserHost.mount is generic over the component's Schema. The bridge
    // accepts the erased type because Next cannot carry that inference across
    // the package boundary; the page still checks its props at the call site.
    const main = BrowserHost.mount(
      component as unknown as Parameters<typeof BrowserHost.mount>[0],
      props as never,
      container,
      { head: false },
    ).pipe(Layer.provide(ApiLive(apiBaseUrl))) as Layer.Layer<
      never,
      never,
      never
    >;

    const fiber = Effect.runFork(
      Layer.launch(main).pipe(
        Effect.catchCause((cause) =>
          Effect.sync(() => {
            console.error("Effect UI root failed", cause);
            const fallback = document.createElement("div");
            fallback.setAttribute("role", "alert");
            fallback.className =
              "m-6 rounded-2xl border border-danger-200 bg-danger-50 p-4 text-sm text-danger-700";
            fallback.textContent =
              "This page could not be loaded. Reload the page to try again.";
            container.replaceChildren(fallback);
          }),
        ),
      ),
    );

    return () => {
      outer.replaceChildren();
      Effect.runFork(Fiber.interrupt(fiber));
    };
  }, [apiBaseUrl, component, props]);

  return <div ref={host} className="contents" data-effect-ui-root />;
}

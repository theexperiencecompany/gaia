"use client";

import type { Component, Renderer } from "@effect/ui";
import { HtmlHydrate } from "@effect/ui/html";
import { ApiLive } from "@heygaia/effect-ui/services/Api";
import { Effect, Fiber, Layer } from "effect";
import { useEffect, useRef } from "react";

/**
 * Adopts HTML that `renderEffectPage` rendered in a server component, then
 * runs the page in the browser. `EffectRoot` is the client-only counterpart:
 * it mounts and fetches; this one hydrates the server's nodes and its query
 * state, so a valid state costs no request.
 *
 * `head: false` because the Next layout owns the document head.
 */
export function EffectHydrateRoot<C extends Component.Any>({
  component,
  props,
  apiBaseUrl,
  html,
  state,
}: {
  readonly component: C;
  readonly props: Component.Props<C>;
  readonly apiBaseUrl: string;
  readonly html: string;
  readonly state: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const adopted = useRef(false);

  useEffect(() => {
    const container = host.current;
    if (!container) return;

    // StrictMode runs setup -> cleanup -> setup, and a re-render with new
    // markup rewrites the container before this effect runs. Either way, the
    // previous root may have touched these nodes, so start from the server
    // markup React just wrote before adopting it again.
    if (adopted.current) container.innerHTML = html;
    adopted.current = true;

    let parsed: Renderer.State;
    try {
      parsed = JSON.parse(state) as Renderer.State;
    } catch (cause) {
      console.error("Effect UI hydration state is not valid JSON", cause);
      return;
    }

    // HtmlHydrate is generic over the component's Schema; the same erasure as
    // EffectRoot, because the inference cannot cross this boundary.
    const main = HtmlHydrate.hydrate(
      component as unknown as Parameters<typeof HtmlHydrate.hydrate>[0],
      props as never,
      container,
      parsed,
      { head: false },
    ).pipe(Layer.provide(ApiLive(apiBaseUrl))) as Layer.Layer<
      never,
      never,
      never
    >;

    const fiber = Effect.runFork(Layer.launch(main));

    return () => {
      Effect.runFork(Fiber.interrupt(fiber));
    };
  }, [apiBaseUrl, component, html, props, state]);

  return (
    <div
      ref={host}
      className="contents"
      data-effect-ui-root
      // Server-rendered by HtmlServer, whose views escape every text node.
      // There is no user-authored HTML on this path.
      // biome-ignore lint/security/noDangerouslySetInnerHtml: trusted renderer output
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

import type { Component } from "@effect/ui";
import { HtmlServer } from "@effect/ui/html";
import type { Api } from "@heygaia/effect-ui/services/Api";
import { Effect } from "effect";
import { cookies, headers } from "next/headers";
import { ApiServerLive } from "./ApiServerLive";

/**
 * `renderToHtml` blocks until the page's queries settle or the budget is
 * spent. A miss renders the loading view and the client fetches it after
 * hydration; it never fails the page.
 */
const SSR_BUDGET_MS = (() => {
  const configured = Number(process.env.EFFECT_UI_SSR_BUDGET_MS);
  return Number.isFinite(configured) && configured >= 0 ? configured : 2_000;
})();

/** What a server component hands its client hydration boundary. */
export interface ServerRenderedEffect {
  readonly html: string;
  /** `HtmlServer.serializeState` output: JSON that is safe inside a script tag. */
  readonly state: string;
}

/**
 * The server's `NEXT_PUBLIC_API_BASE_URL` may be relative. Node's `fetch`
 * needs an absolute URL, and the request's own host is the right origin:
 * it is the same origin the browser would call.
 */
const absoluteBaseUrl = (baseUrl: string, requestHeaders: Headers): string => {
  if (URL.canParse(baseUrl)) return baseUrl;

  const host =
    requestHeaders.get("x-forwarded-host") ?? requestHeaders.get("host");
  if (host === null) {
    throw new Error(
      `Cannot resolve the API base URL ${baseUrl} without a request host`,
    );
  }

  const proto =
    requestHeaders.get("x-forwarded-proto") ??
    (host.startsWith("localhost") ? "http" : "https");
  return new URL(baseUrl, `${proto}://${host}`).toString();
};

/**
 * Renders an Effect UI page in the Next server, with the caller's cookies so
 * the API sees the same session the browser does. The page is rendered by the
 * Effect renderer, not React: Next owns routing, the shell, and the document
 * head; this returns the body markup and the state the client adopts.
 */
export async function renderEffectPage<C extends Component.Any>(
  component: C,
  props: Component.Props<C>,
  options: { readonly apiBaseUrl: string },
): Promise<ServerRenderedEffect> {
  const [cookieStore, requestHeaders] = await Promise.all([
    cookies(),
    headers(),
  ]);

  // `RequestCookies.toString` percent-encodes values (`@` becomes `%40`), and
  // the API matches the decoded value. Re-serialize the decoded pairs instead.
  const cookieHeader = cookieStore
    .getAll()
    .map(({ name, value }) => `${name}=${value}`)
    .join("; ");

  const render = HtmlServer.renderToHtml(
    component as unknown as Parameters<typeof HtmlServer.renderToHtml>[0],
    props as never,
    { budget: SSR_BUDGET_MS },
  ) as Effect.Effect<HtmlServer.Rendered<unknown>, never, Api>;

  const rendered = await Effect.runPromise(
    render.pipe(
      Effect.provide(
        ApiServerLive(
          absoluteBaseUrl(options.apiBaseUrl, requestHeaders),
          cookieHeader,
        ),
      ),
    ),
  );

  return {
    html: rendered.html,
    state: HtmlServer.serializeState(rendered.state),
  };
}

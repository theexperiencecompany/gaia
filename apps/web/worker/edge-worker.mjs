/**
 * The Worker's entry. The default export runs on every request; CachedPages renders the
 * prerendered pages behind Cloudflare's Workers Cache (wrangler.jsonc `exports`), so a hit never runs
 * the app. That cache keys on path, query, Vary and ctx.props only: whatever else changes a
 * page goes into the props, and whatever differs per response (nonce, cookie) is added here, after it.
 */
import { WorkerEntrypoint } from "cloudflare:workers";
import { deployProps, wantsNewest } from "./deploy-key.mjs";
import { BUILD_ID, edgeRoute } from "./edge-routes.mjs";
import { inlineStylesheets, repairAria } from "./html.mjs";
import { serveStaticFile } from "./static-files.mjs";
import { applyLocaleCookie, localeProps, stashLocaleCookie, withLocaleProps } from "./locale.mjs";
import { withScriptNonce } from "./nonce.mjs";
import baseWorker from "./worker.base.js";

export * from "./worker.base.js";

/** How long the edge serves a page before it asks the app for a newer one, in the background. */
const EDGE_FRESH_SECONDS = 600;
/** A page the app itself calls stale is already rebuilding: ask again at once. */
const EDGE_STALE_RETRY_SECONDS = 1;
const EDGE_STALE_SECONDS = 86_400;
const EDGE_CACHE_CONTROL = "cloudflare-cdn-cache-control";
/** The browser asks again on every visit: a page held past a deploy names chunks that are gone. */
const BROWSER_CACHE_CONTROL = "public, max-age=0, must-revalidate";

const REVALIDATE_PATH = "/api/public-pages/revalidate";
const BUILD_FILES = "/_next/static/";
const ASSET_PREFIXES = ["/_next/image", "/images/", "/fonts/", "/.well-known/"];
const ASSET_FILES = new Set(["/favicon.ico", "/robots.txt"]);

const isHtml = (response) => (response.headers.get("content-type") ?? "").includes("text/html");

/** A page's HTML as the edge may hold it: marketing pages carry their stylesheet, app pages link it. */
async function renderPage(request, env, ctx, route) {
  const response = await baseWorker.fetch(request, env, ctx);
  if (!isHtml(response) || route?.app) return response;
  const html = repairAria(await inlineStylesheets(await response.text(), env));
  const headers = new Headers(response.headers);
  headers.delete("content-length");
  return new Response(html, { status: response.status, headers });
}

/** Let the edge hold a page the app marked shareable; anything else keeps the app's own headers. */
function forEdgeCache(response) {
  if (response.status !== 200) return response;
  if (!/s-maxage/i.test(response.headers.get("cache-control") ?? "")) return response;
  const shared = new Response(response.body, response);
  const fresh =
    response.headers.get("x-opennext-cache") === "STALE" ? EDGE_STALE_RETRY_SECONDS : EDGE_FRESH_SECONDS;
  shared.headers.set(EDGE_CACHE_CONTROL, `public, max-age=${fresh}, stale-while-revalidate=${EDGE_STALE_SECONDS}`);
  shared.headers.set("cache-control", BROWSER_CACHE_CONTROL);
  return stashLocaleCookie(shared);
}

/** The page as the running build renders it, for a visitor who asked past the cache. */
async function renderNewest(request, props, env, ctx, route) {
  const page = await renderPage(withLocaleProps(request, props), env, ctx, route);
  return stashLocaleCookie(new Response(page.body, page));
}

export class CachedPages extends WorkerEntrypoint {
  async fetch(request) {
    const route = edgeRoute(new URL(request.url).pathname);
    const page = await renderPage(withLocaleProps(request, this.ctx.props), this.env, this.ctx, route);
    return forEdgeCache(page);
  }

  /** Only the entrypoint that stored a page can purge it. The local runtime has no Workers Cache to purge. */
  async purge(pathPrefixes) {
    await this.ctx.cache?.purge({ pathPrefixes });
  }
}

/** The page a visitor may share with others: a read of a prerendered route, not the app rebuilding one. */
function cacheableRoute(request, { hostname, pathname }, env) {
  if (request.method !== "GET" && request.method !== "HEAD") return undefined;
  if (request.headers.has("x-prerender-revalidate")) return undefined;
  // Every path of the link host is a share link, which the app redirects and no cache may keep.
  if (hostname === env.GAIA_LINK_HOST) return undefined;
  const route = edgeRoute(pathname);
  return route?.prerendered ? route : undefined;
}

/** "/[locale]/(landing)/marketplace/[slug]" names every cached path under "/marketplace". */
const pathPrefixOf = ({ route }) => route.replace("/[locale]/(landing)", "").replace(/\/\[.*$/, "");

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const { hostname, pathname } = url;
    if (pathname.startsWith(BUILD_FILES)) return serveStaticFile(request, env);
    if (ASSET_FILES.has(pathname) || ASSET_PREFIXES.some((prefix) => pathname.startsWith(prefix)))
      return env.ASSETS.fetch(request);

    const cacheable = cacheableRoute(request, url, env);
    if (cacheable) {
      const page = new Request(request);
      // A 304 would pair the browser's old nonce with this response's new one.
      page.headers.delete("if-none-match");
      page.headers.delete("if-modified-since");
      const props = {
        hostname,
        ...localeProps(request, cacheable.translated),
        ...deployProps(request, cacheable, BUILD_ID),
      };
      const response = wantsNewest(request)
        ? await renderNewest(page, props, env, ctx, cacheable)
        : await ctx.exports.CachedPages({ props }).fetch(page);
      return withScriptNonce(applyLocaleCookie(request, response), env);
    }

    const response = await renderPage(request, env, ctx, edgeRoute(pathname));
    if (pathname === REVALIDATE_PATH && response.ok) {
      const { revalidated } = await response.clone().json();
      await ctx.exports.CachedPages.purge(revalidated.map(pathPrefixOf));
    }
    return withScriptNonce(response, env);
  },
};

/** Which copies of a page outlive a deploy (wrangler.jsonc turns the cache's own per-deploy split off). */

/**
 * The cache-key props that tie a copy to a build; none let it outlive the build. A marketing page's HTML works after a
 * deploy, since its files are kept, so it stays fast and refreshes behind the visitor. The app's pages and Next's
 * navigation data must match the running build: Next answers a mismatch with a full page load.
 */
export const deployProps = (request, { app }, buildId) => (app || request.headers.has("rsc") ? { buildId } : {});

/** A hard refresh, and the post-deploy audit, ask for the page as the running build renders it. */
export const wantsNewest = (request) => /no-cache/i.test(request.headers.get("cache-control") ?? "");

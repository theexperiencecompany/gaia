/**
 * Whether this build fronts a self-hosted instance. apps/web/Dockerfile (the
 * self-host image) bakes NEXT_PUBLIC_GAIA_SELFHOST=true; hosted builds never
 * set it. Inlined at build time, so server, middleware and client all agree
 * from first paint without a request, and hosted pages stay static.
 */
export function isSelfhostWeb(): boolean {
  return process.env.NEXT_PUBLIC_GAIA_SELFHOST === "true";
}

const address = (params: object) => Object.values(params).join("/");

/**
 * The params a marketing route prerenders at build: none on a self-host build,
 * which serves no landing pages (its "/" goes into the product), so the image
 * does not carry ~220 MB of SEO pages. Hosted builds load them all.
 * PRERENDER_SAMPLE=true (tools/web-review) keeps each route's first page by
 * address, the one web-screens looks at, out of about 5,000.
 */
export async function prerenderedMarketingParams<T extends object>(
  load: () => Promise<T[]> | T[],
): Promise<T[]> {
  if (isSelfhostWeb()) return [];
  const all = await load();
  if (process.env.PRERENDER_SAMPLE !== "true") return all;
  return all.toSorted((a, b) => (address(a) < address(b) ? -1 : 1)).slice(0, 1);
}

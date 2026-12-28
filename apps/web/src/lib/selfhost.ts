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
 * Marketing slugs verified by verify-prerender-cache.mjs, verify-page-bundles.mjs,
 * and tests/support/marketing-pages.ts. Kept alongside each route's first page
 * under PRERENDER_SMOKE=true (merge-queue check builds) so every smoke, bundle
 * and prerender check exercises the real static pages while skipping ~6,200
 * repetitive SEO permutations that master deploys still build in full.
 */
const SMOKE_MARKETING_SLUGS = new Set([
  "ical",
  "hey-email",
  "slack-teams",
  "calendly",
  "motion",
  "consultants",
  "agent-loop",
  "airtable-notion",
  "desktop",
  "why-open-source",
  "airtable",
  "morning-briefing",
]);

/**
 * Marketing params prerendered at build: none on self-host, first by address
 * under PRERENDER_SAMPLE=true, first plus canonical smoke slugs under
 * PRERENDER_SMOKE=true (CI checks), and every page on hosted production deploys.
 */
export async function prerenderedMarketingParams<T extends object>(
  load: () => Promise<T[]> | T[],
): Promise<T[]> {
  if (isSelfhostWeb()) return [];
  const all = await load();
  if (process.env.PRERENDER_SAMPLE === "true") {
    return all
      .toSorted((a, b) => (address(a) < address(b) ? -1 : 1))
      .slice(0, 1);
  }
  if (process.env.PRERENDER_SMOKE === "true") {
    const sorted = all.toSorted((a, b) => (address(a) < address(b) ? -1 : 1));
    return sorted.filter(
      (item, index) => index === 0 || SMOKE_MARKETING_SLUGS.has(address(item)),
    );
  }
  return all;
}

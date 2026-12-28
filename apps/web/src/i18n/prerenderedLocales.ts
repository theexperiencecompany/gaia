import { isSelfhostWeb } from "@/lib/selfhost";

import { defaultLocale, type Locale, locales } from "./config";

/**
 * Locales the [locale] tree prerenders at build. Self-host serves its
 * marketing pages in the default locale only: all seven multiplied the image
 * by ~1.3 GB of SEO pages nobody crawls on a private instance.
 * PRERENDER_SMOKE=true (non-deploy CI check builds) prerenders en + de so
 * locale routing and translated smoke pages are verified without generating
 * ~6,300 pages on every merge-queue check; master deploys build all locales.
 */
export function prerenderedLocales(): readonly Locale[] {
  if (isSelfhostWeb() || process.env.PRERENDER_SAMPLE === "true") {
    return [defaultLocale];
  }
  if (process.env.PRERENDER_SMOKE === "true") {
    return [defaultLocale, "de"];
  }
  return locales;
}

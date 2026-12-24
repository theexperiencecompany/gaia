/** Build-time only: turns Next's route manifests into the table the edge worker matches paths against. */

const LOCALE_SEGMENT = "[locale]";
const APP_GROUP = "/(main)/";

const segmentsOf = (route) => route.split("/").filter(Boolean);
const isDynamic = (segment) => segment.startsWith("[");
const isCatchAll = (segment) => segment.startsWith("[...") || segment.startsWith("[[...");
const escapeRegex = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

function rank(segment) {
  if (segment === undefined) return 3;
  if (isCatchAll(segment)) return 2;
  return isDynamic(segment) ? 1 : 0;
}

function segmentPattern(segment) {
  if (isCatchAll(segment)) return "/.+";
  return isDynamic(segment) ? "/[^/]+" : `/${escapeRegex(segment)}`;
}

/** Next's match order: at the first segment that differs, a literal beats a parameter and a parameter beats a catch-all. */
function bySpecificity(a, b) {
  const [left, right] = [segmentsOf(a.route), segmentsOf(b.route)];
  for (let i = 0; i < Math.max(left.length, right.length); i++) {
    const difference = rank(left[i]) - rank(right[i]);
    if (difference) return difference;
  }
  return 0;
}

function sourceOf(route, locales) {
  const [first, ...rest] = segmentsOf(route);
  const localized = first === LOCALE_SEGMENT;
  const prefix = localized ? `(?:/(?:${locales.map(escapeRegex).join("|")}))?` : "";
  const segments = localized ? rest : segmentsOf(route);
  const body = segments
    .map(segmentPattern)
    .join("");
  return `^${prefix}${body || "/?"}/?$`;
}

/** One entry per page and route handler, most specific first. */
export function edgeRoutes({ appPathRoutes, prerenderManifest, locales, isTranslatedPath }) {
  const prerendered = new Set([
    ...Object.values(prerenderManifest.routes).map(({ srcRoute }) => srcRoute),
    ...Object.keys(prerenderManifest.routes),
    ...Object.keys(prerenderManifest.dynamicRoutes),
  ]);
  return Object.entries(appPathRoutes)
    .map(([file, route]) => ({
      route,
      source: sourceOf(route, locales),
      prerendered: prerendered.has(route),
      translated: isTranslatedPath(route.replace(`/${LOCALE_SEGMENT}`, "")),
      app: file.includes(APP_GROUP),
    }))
    .sort(bySpecificity)
    .map(({ route: _, ...entry }) => entry);
}

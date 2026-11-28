/**
 * The document events the integrations route uses while its React chrome and
 * its Effect UI list are two trees on one page.
 *
 * - `search` and `refresh` go from the React header / React sidebar into the
 *   Effect root.
 * - `clearSearch`, `open` and `reactRefresh` go from the Effect root into the
 *   React tree.
 *
 * They live in their own module with no imports, so the React route can read
 * the names without pulling `@effect/ui` into its bundle.
 */

/** React header search input -> Effect root. `detail` is the query string. */
export const INTEGRATIONS_SEARCH_EVENT = "gaia:integrations-search";

/** React sidebar / deep link after a connection change -> Effect root. */
export const INTEGRATIONS_REFRESH_EVENT = "gaia:integrations-refresh";

/** Effect "Clear filters" -> React header, which owns the search input. */
export const INTEGRATIONS_CLEAR_SEARCH_EVENT = "gaia:integrations-clear-search";

/** Effect row click -> React sidebar. `detail` is the integration id. */
export const INTEGRATIONS_OPEN_EVENT = "gaia:integrations-open";

/** Effect connect succeeded -> React query cache, which the sidebar reads. */
export const INTEGRATIONS_REACT_REFRESH_EVENT =
  "gaia:integrations-react-refresh";

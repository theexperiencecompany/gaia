import { Command, Component, Query, UiSchema } from "@effect/ui";
import { Html, HtmlSubscription } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import {
  INTEGRATIONS_CLEAR_SEARCH_EVENT,
  INTEGRATIONS_OPEN_EVENT,
  INTEGRATIONS_REACT_REFRESH_EVENT,
  INTEGRATIONS_REFRESH_EVENT,
  INTEGRATIONS_SEARCH_EVENT,
} from "./events";

/**
 * `/integrations`, ported 1:1 from
 * apps/web/src/app/[locale]/(main)/integrations/page.tsx,
 * features/integrations/components/IntegrationsList.tsx, CategoryFilter.tsx,
 * IntegrationSection.tsx, IntegrationIcon.tsx and InstanceSetupNotice.tsx.
 *
 * Classes and DOM shape are copied from the rendered React page. HeroUI's
 * Chip, Button, Skeleton and the gaia-icons glyphs are rebuilt from
 * `@heroui/theme`'s resolved class strings and the icons package's paths; the
 * only selector rewrites are the ones HeroUI drives from JavaScript
 * (`data-[hover=true]:` → `hover:`, `data-[pressed=true]:` →
 * `active:`, `data-[focus-visible=true]:` → `focus-visible:`).
 *
 * Not ported (React-only or not visible in the list):
 *
 * - The page header (title + search field) and the "Request an Integration"
 *   button: React chrome, rendered by the route. The header search reaches
 *   this tree as a document event (see `events.ts`).
 * - The `IntegrationsBanner` above the list: it needs the deployment's setup
 *   status and opens `ComposioCatalogModal`, both React-only.
 * - The right sidebar (`IntegrationSidebar`) and everything in it: connect,
 *   disconnect, delete, publish, publish state, bearer-token form. A row click
 *   asks the React tree to open it. Connect from a row is handled here because
 *   the button is part of the list.
 * - Toasts. The list shows no toast on connect; React does.
 * - Fuse.js ranking. `apps/web` owns that dependency, so the search here keeps
 *   Fuse's field order and its substring fallback but not its typo tolerance.
 * - The integration-status WebSocket; the query is invalidated by the React
 *   tree's events instead.
 */

/** The subset of `MyIntegrationItem` this page renders. */
export const MyIntegration = Schema.Struct({
  id: Schema.String,
  name: Schema.String,
  description: Schema.String,
  category: Schema.String,
  status: Schema.Literals(["connected", "created", "expired", "not_connected"]),
  source: Schema.Literals(["platform", "custom"]),
  managedBy: Schema.Literals(["self", "composio", "mcp", "internal"]),
  authType: Schema.optional(
    Schema.NullOr(Schema.Literals(["none", "oauth", "bearer"])),
  ),
  available: Schema.optional(Schema.Boolean),
  requiresAuth: Schema.optional(Schema.Boolean),
  isFeatured: Schema.optional(Schema.Boolean),
  expiredAt: Schema.optional(Schema.NullOr(Schema.String)),
  instanceSetupRequired: Schema.optional(Schema.Boolean),
  iconUrl: Schema.optional(Schema.NullOr(Schema.String)),
  createdBy: Schema.optional(Schema.NullOr(Schema.String)),
});

export type MyIntegration = typeof MyIntegration.Type;

export const MyIntegrationsResponse = Schema.Struct({
  integrations: Schema.Array(MyIntegration),
});

export const IntegrationStatusesResponse = Schema.Struct({
  statuses: Schema.Record(Schema.String, Schema.Boolean),
});

export const CurrentUser = Schema.Struct({
  user_id: Schema.optional(Schema.NullOr(Schema.String)),
  role: Schema.optional(Schema.NullOr(Schema.Literals(["admin", "member"]))),
});

export type CurrentUser = typeof CurrentUser.Type;

/** What `GET /user/me` answers before it has, without inventing a user. */
const NO_USER: CurrentUser = {};

const NO_STATUSES: Readonly<Record<string, boolean>> = {};

export class ListIntegrations extends Query.Service<ListIntegrations>()(
  "Integrations/ListIntegrations",
  {
    success: Schema.Array(MyIntegration),
    error: ApiError,
    staleTime: "5 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request(
            "/integrations/me/snapshot",
            { method: "GET" },
            MyIntegrationsResponse,
          )
          .pipe(Effect.map((response) => response.integrations));
    }),
  );
}

export class ListIntegrationStatuses extends Query.Service<ListIntegrationStatuses>()(
  "Integrations/ListIntegrationStatuses",
  {
    success: IntegrationStatusesResponse,
    error: ApiError,
    staleTime: "30 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request(
          "/integrations/status",
          { method: "GET" },
          IntegrationStatusesResponse,
        );
    }),
  );
}

export class GetCurrentUser extends Query.Service<GetCurrentUser>()(
  "Integrations/GetCurrentUser",
  {
    success: CurrentUser,
    error: ApiError,
    staleTime: "1 minute",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/user/me", { method: "GET" }, CurrentUser);
    }),
  );
}

/** The API's answer to `POST /integrations/connect/{id}`. */
const ConnectResponse = Schema.Struct({
  status: Schema.Literals(["connected", "redirect", "error"]),
  name: Schema.optional(Schema.NullOr(Schema.String)),
  redirectUrl: Schema.optional(Schema.NullOr(Schema.String)),
  error: Schema.optional(Schema.NullOr(Schema.String)),
  integrationId: Schema.optional(Schema.String),
  message: Schema.optional(Schema.NullOr(Schema.String)),
  toolsCount: Schema.optional(Schema.NullOr(Schema.Number)),
});

export const IntegrationsMessage = UiSchema.TaggedEnum({
  UpdatedSearchQuery: { query: Schema.String },
  PressedCategory: { category: Schema.String },
  PressedClearFilters: {},
  PressedIntegration: { id: Schema.String },
  PressedConnect: { id: Schema.String },
  SucceededConnect: {},
  FailedConnect: { message: Schema.String },
  RefreshRequested: {},
});

type IntegrationsH = H<typeof IntegrationsMessage.Type>;

const dispatch = (event: string, detail?: unknown) =>
  Effect.sync(() => {
    if (typeof document === "undefined") return;
    document.dispatchEvent(
      detail === undefined
        ? new Event(event)
        : new CustomEvent(event, { detail }),
    );
  });

export class OpenIntegrationPanel extends Command.Service<OpenIntegrationPanel>()(
  "Integrations/OpenIntegrationPanel",
  { args: { id: Schema.String } },
) {
  static readonly layer = this.toLayer(({ id }) =>
    dispatch(INTEGRATIONS_OPEN_EVENT, id),
  );
}

export class ClearHeaderSearch extends Command.Service<ClearHeaderSearch>()(
  "Integrations/ClearHeaderSearch",
) {
  static readonly layer = this.toLayer(() =>
    dispatch(INTEGRATIONS_CLEAR_SEARCH_EVENT),
  );
}

export class NotifyReactRefresh extends Command.Service<NotifyReactRefresh>()(
  "Integrations/NotifyReactRefresh",
) {
  static readonly layer = this.toLayer(() =>
    dispatch(INTEGRATIONS_REACT_REFRESH_EVENT),
  );
}

export class RefreshIntegrations extends Command.Service<RefreshIntegrations>()(
  "Integrations/RefreshIntegrations",
) {
  static readonly layer = this.toLayer(() =>
    Effect.all(
      [ListIntegrations.invalidate(), ListIntegrationStatuses.invalidate()],
      { discard: true },
    ),
  );
}

/**
 * Copied from apps/web/src/lib/url-safety.ts: a callback's redirect must be an
 * http(s)/mailto URL or a same-origin path, never `javascript:`.
 */
const sanitizeRedirectUrl = (url: string): string | null => {
  const isInternal = (() => {
    if (!url.startsWith("/")) return false;
    try {
      return (
        new URL(url, "https://internal.invalid").origin ===
        "https://internal.invalid"
      );
    } catch {
      return false;
    }
  })();
  if (isInternal) return url;

  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" ||
      parsed.protocol === "https:" ||
      parsed.protocol === "mailto:"
      ? url
      : null;
  } catch {
    return null;
  }
};

/** The catalog's `redirect_path`: this page, without the callback's params. */
const currentRedirectPath = (): string => {
  if (typeof window === "undefined") return "/integrations";
  const url = new URL(window.location.href);
  url.searchParams.delete("integration");
  url.searchParams.delete("oauth_success");
  url.searchParams.delete("oauth_error");
  return url.pathname + url.search;
};

export class ConnectIntegration extends Command.Service<ConnectIntegration>()(
  "Integrations/ConnectIntegration",
  {
    args: { id: Schema.String },
    success: IntegrationsMessage,
    invalidates: () => [ListIntegrations, ListIntegrationStatuses],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;

      return ({ id }) =>
        api
          .request(
            `/integrations/connect/${encodeURIComponent(id.toLowerCase())}`,
            {
              method: "POST",
              body: JSON.stringify({ redirect_path: currentRedirectPath() }),
            },
            ConnectResponse,
          )
          .pipe(
            Effect.matchEffect({
              onFailure: (error: ApiError) =>
                Effect.succeed(
                  IntegrationsMessage.FailedConnect({ message: error.message }),
                ),
              onSuccess: (
                response,
              ): Effect.Effect<typeof IntegrationsMessage.Type> => {
                if (response.status !== "redirect") {
                  return Effect.succeed(
                    response.status === "error"
                      ? IntegrationsMessage.FailedConnect({
                          message:
                            response.error ?? "Failed to connect integration",
                        })
                      : IntegrationsMessage.SucceededConnect(),
                  );
                }

                const target = sanitizeRedirectUrl(response.redirectUrl ?? "");
                if (target === null) {
                  return Effect.succeed(
                    IntegrationsMessage.FailedConnect({
                      message: "Invalid redirect URL received from server",
                    }),
                  );
                }

                return Effect.sync(() => {
                  window.location.href = target;
                }).pipe(Effect.as(IntegrationsMessage.SucceededConnect()));
              },
            }),
          );
    }),
  );
}

const ALL_CATEGORIES = "all";

const CONNECT_ACTION_LABEL = {
  connected: "Connected",
  pending: "Retry",
  expired: "Reconnect",
  disconnected: "Connect",
} as const;

type ConnectionState = keyof typeof CONNECT_ACTION_LABEL;

/** `integrationConnectionState` from @shared/utils. */
const connectionState = (status: MyIntegration["status"]): ConnectionState =>
  status === "connected"
    ? "connected"
    : status === "created"
      ? "pending"
      : status === "expired"
        ? "expired"
        : "disconnected";

/** `INTEGRATION_STATE_ORDER` from @shared/utils. */
const STATE_ORDER: Record<ConnectionState, number> = {
  expired: 0,
  pending: 1,
  connected: 2,
  disconnected: 3,
};

/** `reconcileIntegrationStatus` from @shared/utils. */
const reconcileStatus = (
  snapshot: MyIntegration["status"],
  connected: boolean | undefined,
  managedBy: MyIntegration["managedBy"] | undefined,
  requiresAuth: boolean | undefined,
): MyIntegration["status"] => {
  if (connected === undefined) return snapshot;
  if (connected && snapshot !== "connected") return "connected";
  if (
    !connected &&
    snapshot === "connected" &&
    managedBy === "mcp" &&
    requiresAuth === true
  ) {
    return "created";
  }
  return snapshot;
};

/** `byConnectionStateThenName` from features/integrations/utils/catalog.ts. */
const byConnectionStateThenName = (
  a: MyIntegration,
  b: MyIntegration,
): number => {
  const priorityA = STATE_ORDER[connectionState(a.status)];
  const priorityB = STATE_ORDER[connectionState(b.status)];
  if (priorityA !== priorityB) return priorityA - priorityB;
  return a.name.localeCompare(b.name);
};

/** `useIntegrations`' memo: reconcile the separate status pass, then sort. */
const normalizeIntegrations = (
  items: readonly MyIntegration[],
  statuses: Readonly<Record<string, boolean>>,
): readonly MyIntegration[] =>
  items
    .map((item) => ({
      ...item,
      status: reconcileStatus(
        item.status,
        statuses[item.id],
        item.managedBy,
        item.requiresAuth,
      ),
    }))
    .toSorted(byConnectionStateThenName);

/** `getCategoryLabel` from features/integrations/constants/categories.ts. */
const getCategoryLabel = (categoryId: string): string =>
  categoryId
    .split("_")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");

/** `CATEGORY_DISPLAY_PRIORITY` from the same file. */
const CATEGORY_DISPLAY_PRIORITY: Record<string, number> = {
  created_by_you: 0,
  productivity: 1,
  developer: 2,
  business: 3,
  social: 4,
  communication: 5,
};

const sortCategories = (categories: readonly string[]): readonly string[] =>
  categories.toSorted(
    (a, b) =>
      (CATEGORY_DISPLAY_PRIORITY[a] ?? 100) -
      (CATEGORY_DISPLAY_PRIORITY[b] ?? 100),
  );

/**
 * `useIntegrationSearch`, without Fuse's typo tolerance (this package cannot
 * import `fuse.js`). Fields and precedence follow Fuse's weights: name, then
 * description, id and category, alphabetical inside a tier.
 */
const SEARCH_FIELD_SCORES: ReadonlyArray<
  (integration: MyIntegration) => [value: string, score: number]
> = [
  (integration) => [(integration.description ?? "").toLowerCase(), 3],
  (integration) => [integration.id.toLowerCase(), 4],
  (integration) => [integration.category.toLowerCase(), 5],
];

const searchScore = (integration: MyIntegration, needle: string): number => {
  const name = integration.name.toLowerCase();

  if (name.includes(needle)) {
    if (name === needle) return 0;
    return name.startsWith(needle) ? 1 : 2;
  }

  for (const field of SEARCH_FIELD_SCORES) {
    const [value, score] = field(integration);
    if (value.includes(needle)) return score;
  }

  return -1;
};

const searchIntegrations = (
  integrations: readonly MyIntegration[],
  query: string,
): readonly MyIntegration[] => {
  const needle = query.toLowerCase();

  return integrations
    .map((integration) => ({
      integration,
      name: integration.name,
      score: searchScore(integration, needle),
    }))
    .filter((match) => match.score >= 0)
    .sort((a, b) => a.score - b.score || a.name.localeCompare(b.name))
    .map((match) => match.integration);
};

const filterIntegrations = (
  integrations: readonly MyIntegration[],
  searchQuery: string,
  selectedCategory: string,
): readonly MyIntegration[] => {
  let results = integrations;

  if (selectedCategory !== ALL_CATEGORIES) {
    results =
      selectedCategory === "created_by_you"
        ? results.filter((integration) => integration.createdBy)
        : results.filter(
            (integration) => integration.category === selectedCategory,
          );
  }

  const query = searchQuery.trim();
  if (query !== "") {
    const matches = searchIntegrations(integrations, query);
    results =
      matches.length === 0
        ? results.filter(
            (integration) =>
              integration.name.toLowerCase().includes(query.toLowerCase()) ||
              (integration.description ?? "")
                .toLowerCase()
                .includes(query.toLowerCase()) ||
              integration.id.toLowerCase().includes(query.toLowerCase()),
          )
        : matches;
  }

  return results;
};

// ---------------------------------------------------------------------------
// HeroUI class strings, resolved from @heroui/theme.
// ---------------------------------------------------------------------------

const CHIP_BASE =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full";
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-1";
const CATEGORY_CHIP = CHIP_BASE.replace("h-6 text-tiny", "h-7 text-small");
const CATEGORY_CHIP_CONTENT = CHIP_CONTENT.replace("px-1", "px-2");
const CHIP_COLORS = {
  default: "bg-default/40 text-default-700",
  primary: "bg-primary/20 text-primary-600",
  primarySolid: "bg-primary text-primary-foreground",
  success: "bg-success/20 text-success-700 dark:text-success",
} as const;

const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu active:scale-[0.97] cursor-pointer outline-solid outline-transparent focus-visible:z-10 focus-visible:outline-2 focus-visible:outline-focus focus-visible:outline-offset-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none";
const BUTTON_SM = "px-3 min-w-16 h-8 text-tiny gap-2 rounded-small";
const BUTTON_FLAT_PRIMARY =
  "bg-primary/20 text-primary-600 hover:opacity-hover";
const BUTTON_FLAT_WARNING =
  "bg-warning/20 text-warning-700 dark:text-warning hover:opacity-hover";
const BUTTON_LIGHT_PRIMARY = "bg-transparent text-primary hover:bg-primary/20";

const SKELETON_BASE =
  "group relative overflow-hidden bg-content3 dark:bg-content2 pointer-events-none before:opacity-100 before:absolute before:inset-0 before:-translate-x-full before:border-t before:border-content4/30 before:bg-gradient-to-r before:from-transparent before:via-content4 dark:before:via-default-700/10 before:to-transparent after:opacity-100 after:absolute after:inset-0 after:-z-10 after:bg-content3 dark:after:bg-content2 data-[loaded=true]:pointer-events-auto data-[loaded=true]:overflow-visible data-[loaded=true]:!bg-transparent data-[loaded=true]:before:opacity-0 data-[loaded=true]:before:-z-10 data-[loaded=true]:before:animate-none data-[loaded=true]:after:opacity-0 before:animate-shimmer transition-background !duration-300";
const SKELETON_CONTENT =
  "opacity-0 group-data-[loaded=true]:opacity-100 transition-opacity motion-reduce:transition-none !duration-300";

// ---------------------------------------------------------------------------
// Icons, from @theexperiencecompany/gaia-icons and @shared/icons.
// ---------------------------------------------------------------------------

const PACKAGE_OPEN_PATHS = [
  "M4.35044 7.774C4.32174 7.79096 4.1703 7.90406 3.98732 8.04259C4.33255 8.2718 4.90262 8.55067 5.72686 8.94271L8.64806 10.3321C10.5147 11.2199 11.239 11.5457 12 11.5457C12.761 11.5457 13.4853 11.2199 15.3519 10.3321L18.2731 8.94271C19.0974 8.55067 19.6674 8.2718 20.0127 8.04258C19.8297 7.90406 19.6783 7.79096 19.6496 7.774C19.331 7.5859 18.8226 7.36842 18.0116 7.02533C17.5253 6.81962 17.3186 6.30224 17.5499 5.86974C17.7812 5.43723 18.3629 5.25338 18.8492 5.45909L18.9153 5.48704C19.6401 5.79361 20.2788 6.06373 20.7281 6.32909C21.174 6.59237 21.75 7.03217 21.75 7.75763L21.75 17.2103C21.75 18.3359 20.9408 19.0901 19.9311 19.7055C18.9125 20.3264 17.2009 21.0608 15.308 21.8729C13.8908 22.4815 12.9743 22.875 12 22.875C11.0257 22.875 10.1092 22.4814 8.69202 21.8729C6.79913 21.0608 5.08751 20.3264 4.0689 19.7055C3.05921 19.0901 2.25 18.3359 2.25 17.2103L2.25 7.75763C2.25 7.03217 2.826 6.59237 3.27186 6.32909C3.72124 6.06372 4.35993 5.79359 5.08479 5.48702L5.15082 5.45909C5.63709 5.25338 6.21879 5.43723 6.45008 5.86974C6.68137 6.30224 6.47466 6.81962 5.98838 7.02534C5.17738 7.36842 4.66899 7.5859 4.35044 7.774ZM6.65435 12.7604C6.28029 12.5825 5.83283 12.7415 5.65491 13.1155C5.477 13.4896 5.63601 13.9371 6.01007 14.115L8.00395 15.0633C8.37801 15.2412 8.82547 15.0822 9.00338 14.7082C9.1813 14.3341 9.02229 13.8866 8.64823 13.7087L6.65435 12.7604Z",
  "M12 1.125C12.5523 1.125 13 1.57272 13 2.125V4.125C13 4.67728 12.5523 5.125 12 5.125C11.4477 5.125 11 4.67728 11 4.125V2.125C11 1.57272 11.4477 1.125 12 1.125ZM7.4 2.325C7.84183 1.99363 8.46863 2.08317 8.8 2.525L10.3 4.525C10.6314 4.96683 10.5418 5.59363 10.1 5.925C9.65817 6.25637 9.03137 6.16683 8.7 5.725L7.2 3.725C6.86863 3.28317 6.95817 2.65637 7.4 2.325ZM16.6 2.325C17.0418 2.65637 17.1314 3.28317 16.8 3.725L15.3 5.725C14.9686 6.16683 14.3418 6.25637 13.9 5.925C13.4582 5.59363 13.3686 4.96683 13.7 4.525L15.2 2.525C15.5314 2.08317 16.1582 1.99363 16.6 2.325Z",
];

const COMPUTER_PATHS = [
  "M16.0549 2.25C17.4225 2.24998 18.5248 2.24996 19.3918 2.36652C20.2919 2.48754 21.0497 2.74643 21.6517 3.34835C22.2536 3.95027 22.5125 4.70814 22.6335 5.60825C22.75 6.47522 22.75 7.57754 22.75 8.94513V11.0549C22.75 12.4225 22.75 13.5248 22.6335 14.3918C22.5125 15.2919 22.2536 16.0497 21.6517 16.6517C21.0497 17.2536 20.2919 17.5125 19.3918 17.6335C18.5248 17.75 17.4225 17.75 16.0549 17.75H16.0549H7.94513H7.94512C6.57754 17.75 5.47522 17.75 4.60825 17.6335C3.70814 17.5125 2.95027 17.2536 2.34835 16.6517C1.74643 16.0497 1.48754 15.2919 1.36652 14.3918C1.24996 13.5248 1.24998 12.4225 1.25 11.0549V11.0549V8.94513V8.94511C1.24998 7.57753 1.24996 6.47521 1.36652 5.60825C1.48754 4.70814 1.74643 3.95027 2.34835 3.34835C2.95027 2.74643 3.70814 2.48754 4.60825 2.36652C5.47521 2.24996 6.57753 2.24998 7.94511 2.25H7.94513H16.0549H16.0549Z",
  "M10.5 16.75C10.5 16.1977 10.9477 15.75 11.5 15.75H12.5C13.0523 15.75 13.5 16.1977 13.5 16.75V19.25C13.5 19.5261 13.7239 19.75 14 19.75H16C16.5523 19.75 17 20.1977 17 20.75C17 21.3023 16.5523 21.75 16 21.75H8C7.44772 21.75 7 21.3023 7 20.75C7 20.1977 7.44772 19.75 8 19.75H10C10.2761 19.75 10.5 19.5261 10.5 19.25V16.75Z",
];

const REDO_PATHS = [
  "M2 12C2 6.47715 6.47715 2 12 2C14.9889 2 17.6709 3.31182 19.5024 5.38831C19.5137 5.25945 19.5254 5.12073 19.5379 4.97098L19.7101 2.91722C19.7563 2.36687 20.2398 1.95812 20.7902 2.00426C21.3405 2.0504 21.7493 2.53395 21.7031 3.0843L21.5258 5.19892C21.4683 5.88633 21.4172 6.49623 21.3121 6.98217C21.1986 7.5067 20.9934 8.03775 20.5195 8.44645C20.0398 8.86012 19.4836 8.97751 18.9485 8.99743C18.4619 9.01555 17.8689 8.95466 17.2125 8.88726L15.1046 8.67103C14.5552 8.61467 14.1555 8.12361 14.2118 7.5742C14.2682 7.0248 14.7593 6.62511 15.3087 6.68147L17.353 6.89117C17.7022 6.92699 17.9871 6.95569 18.2251 6.97474C16.7575 5.15886 14.5138 4 12 4C7.58172 4 4 7.58172 4 12C4 16.4183 7.58172 20 12 20C16.4183 20 20 16.4183 20 12C20 11.4477 20.4477 11 21 11C21.5523 11 22 11.4477 22 12C22 17.5228 17.5228 22 12 22C6.47715 22 2 17.5228 2 12Z",
];

/** Config-driven icons (`todos`, `reminders`, `skills`) from `@shared/icons`. */
const COMPONENT_ICONS: Record<
  string,
  { paths: readonly string[]; iconColor: string }
> = {
  todos: {
    paths: [
      "M10.0001 6C10.0001 5.44772 10.4478 5 11.0001 5L21.0001 5C21.5523 5 22.0001 5.44772 22.0001 6C22.0001 6.55229 21.5523 7 21.0001 7L11.0001 7C10.4478 7 10.0001 6.55228 10.0001 6Z",
      "M10.0001 12C10.0001 11.4477 10.4478 11 11.0001 11L21.0001 11C21.5523 11 22.0001 11.4477 22.0001 12C22.0001 12.5523 21.5523 13 21.0001 13L11.0001 13C10.4478 13 10.0001 12.5523 10.0001 12Z",
      "M10.0001 18C10.0001 17.4477 10.4478 17 11.0001 17L21.0001 17C21.5523 17 22.0001 17.4477 22.0001 18C22.0001 18.5523 21.5523 19 21.0001 19L11.0001 19C10.4478 19 10.0001 18.5523 10.0001 18Z",
      "M8.84805 3.47013C9.14076 3.93847 8.99839 4.55542 8.53005 4.84813C7.75686 5.33138 6.98448 6.3867 6.3683 7.46502C6.07336 7.98116 5.8363 8.46252 5.67308 8.81493C5.61077 8.94769 5.48414 9.24118 5.42861 9.37133C5.28354 9.7337 4.9407 9.97901 4.55087 9.99884C4.16093 10.0187 3.79511 9.80976 3.61406 9.46384C3.44083 9.13283 3.16061 8.82288 2.89212 8.58028C2.78719 8.48167 2.55609 8.30602 2.45365 8.23052C1.99126 7.92886 1.8608 7.3095 2.1623 6.84694C2.46388 6.38426 3.08343 6.25366 3.5461 6.55524C3.6823 6.64701 4.0182 6.89088 4.27229 7.13214C4.38098 6.92332 4.50113 6.70143 4.63181 6.47274C5.26563 5.36357 6.24325 3.91889 7.47006 3.15214C7.93839 2.85943 8.55534 3.0018 8.84805 3.47013Z",
      "M8.84805 14.4701C9.14076 14.9385 8.99839 15.5554 8.53005 15.8481C7.75686 16.3314 6.98448 17.3867 6.3683 18.465C6.07336 18.9812 5.8363 19.4625 5.67308 19.8149C5.61077 19.9477 5.48414 20.2412 5.42861 20.3713C5.28354 20.7337 4.9407 20.979 4.55087 20.9988C4.16093 21.0187 3.79511 20.8098 3.61406 20.4638C3.44083 20.1328 3.16061 19.8229 2.89212 19.5803C2.78719 19.4817 2.55609 19.306 2.45365 19.2305C1.99126 18.9289 1.8608 18.3095 2.1623 17.8469C2.46388 17.3843 3.08343 17.2537 3.5461 17.5552C3.6823 17.647 4.0182 17.8909 4.27229 18.1321C4.38098 17.9233 4.50113 17.7014 4.63181 17.4727C5.26563 16.3636 6.24325 14.9189 7.47006 14.1521C7.93839 13.8594 8.55534 14.0018 8.84805 14.4701Z",
    ],
    iconColor: "text-emerald-400",
  },
  reminders: {
    paths: [
      "M11.9999 3.24992C17.1085 3.24996 21.2499 7.39131 21.2499 12.4999C21.2499 14.7002 20.4801 16.7197 19.1972 18.3075L20.9521 20.04L21.0214 20.1161C21.3439 20.5068 21.3245 21.0857 20.9609 21.454C20.5969 21.8222 20.0177 21.8493 19.623 21.5312L19.5468 21.4638L17.7792 19.7187C16.1956 20.9881 14.1874 21.7499 11.9999 21.7499C9.8219 21.7499 7.82155 20.9948 6.24114 19.7353L4.44524 21.4726C4.04825 21.8562 3.415 21.8448 3.03117 21.4482C2.64748 21.0511 2.65776 20.4179 3.05461 20.0341L4.81926 18.329C3.52614 16.738 2.74992 14.71 2.74992 12.4999C2.74992 7.39129 6.89129 3.24992 11.9999 3.24992ZM11.9999 6.99992C11.4476 6.99992 10.9999 7.44764 10.9999 7.99992V12.4999C10.9999 12.7651 11.1054 13.0194 11.2929 13.207L13.2929 15.207L13.3691 15.2753C13.7618 15.5957 14.3408 15.5731 14.707 15.207C15.0731 14.8408 15.0957 14.2618 14.7753 13.8691L14.707 13.7929L12.9999 12.0859V7.99992C12.9999 7.44764 12.5522 6.99992 11.9999 6.99992ZM4.54289 2.54289C4.93342 2.15237 5.56643 2.15237 5.95696 2.54289C6.3474 2.93342 6.34746 3.56646 5.95696 3.95696L2.95696 6.95696C2.56646 7.34746 1.93342 7.3474 1.54289 6.95696C1.15237 6.56643 1.15237 5.93342 1.54289 5.54289L4.54289 2.54289ZM18.0429 2.54289C18.409 2.17679 18.988 2.15423 19.3808 2.47453L19.457 2.54289L22.457 5.54289L22.5253 5.61907C22.8457 6.01184 22.8231 6.59084 22.457 6.95696C22.0908 7.32282 21.5117 7.34559 21.1191 7.02532L21.0429 6.95696L18.0429 3.95696L17.9745 3.88078C17.6543 3.4881 17.677 2.90902 18.0429 2.54289Z",
    ],
    iconColor: "text-blue-400",
  },
  skills: {
    paths: [
      "M9.22109 1.77944C9.81481 1.35936 10.537 1.15921 11.4458 1.4127L13.8325 2.07848C13.8416 2.081 13.8506 2.08351 13.8597 2.08603C14.1284 2.16057 14.4011 2.2362 14.6358 2.3922C14.867 2.5459 15.0426 2.76335 15.2154 2.97744C15.2249 2.98916 15.2343 3.00087 15.2438 3.01255C17.8746 6.25797 19.6151 8.80916 21.0951 12.061L21.1211 12.1181C21.683 13.3527 22.1427 14.3625 22.3793 15.2434C22.6309 16.1796 22.6492 17.0303 22.2892 17.9326C21.9294 18.8342 21.3484 19.4157 20.5396 19.8662C19.7935 20.2819 18.8183 20.6029 17.6512 20.9871L17.5853 21.0088C15.2202 21.7875 13.0748 21.9411 10.669 21.1702C10.5552 21.1337 10.4982 21.1154 10.4464 21.1263C10.3947 21.1372 10.3486 21.178 10.2565 21.2596C9.06157 22.3172 7.4536 22.815 5.89022 22.8005C4.19129 22.7847 2.45145 22.163 1.26278 20.8727C1.13521 20.7342 1.06439 20.5528 1.06439 20.3645V12.9847C1.06439 12.7865 1.14288 12.5963 1.28271 12.4558C2.54574 11.1863 4.3828 10.5792 6.17075 10.56C7.07432 10.5504 7.99408 10.6904 8.85058 10.9895C9.09937 11.0764 9.22377 11.1199 9.25055 11.2233C9.27734 11.3268 9.18115 11.4347 8.98877 11.6504C8.81557 11.8447 8.65173 12.0525 8.50132 12.266C8.02966 12.9356 7.62678 13.7511 7.47666 14.5559C7.4007 14.9631 7.66922 15.3547 8.07641 15.4307C8.48359 15.5067 8.87526 15.2381 8.95122 14.831C9.05076 14.2973 9.33981 13.6804 9.72762 13.1298C9.9928 12.7534 10.2755 12.4483 10.5287 12.2379C10.6157 12.1655 10.6592 12.1294 10.7768 12.0747C10.8943 12.0199 10.9654 12.0072 11.1075 11.9816C11.9594 11.8286 12.7693 11.8714 13.5199 12.0602C13.6645 12.0965 13.7368 12.1147 13.7764 12.0789C13.816 12.0431 13.8054 11.9703 13.7842 11.8247C13.7289 11.4458 13.691 11.0636 13.6531 10.6816C13.6261 10.4089 13.599 10.1363 13.5657 9.86518C13.5521 9.75492 13.5276 9.5828 13.5087 9.45328C13.4918 9.3374 13.4511 9.22583 13.3827 9.13079C13.2693 8.97326 13.1508 8.81941 13.0323 8.66564C13.0046 8.62968 12.9769 8.59373 12.9492 8.55773C12.877 8.46325 12.8063 8.36857 12.7358 8.2742C12.5251 7.99224 12.3166 7.71304 12.0766 7.45C12.0344 7.40377 11.9727 7.38121 11.9105 7.38823C11.6833 7.41389 11.1191 7.47931 10.8177 7.52906C10.211 7.62923 9.32818 7.5868 8.55028 7.34485C7.81153 7.11509 6.86673 6.60129 6.6827 5.54599C6.5917 5.02411 6.73502 4.58758 6.98359 4.1958C7.19713 3.85924 7.5213 3.50751 7.86712 3.13228C7.95854 3.03307 8.04841 2.9325 8.13787 2.83152C8.44701 2.48261 8.8162 2.06592 9.22109 1.77944Z",
    ],
    iconColor: "text-rose-400",
  },
};

/** `INTEGRATION_LOGO_FILES` from libs/shared/ts/src/icons/integration-logos.ts. */
const INTEGRATION_LOGO_FILES: Record<string, string> = {
  gmail: "gmail.webp",
  googledocs: "googledocs.webp",
  googledrive: "googledrive.webp",
  googlesheets: "googlesheets.webp",
  search: "google.webp",
  weather: "weather.webp",
  notion: "notion.webp",
  twitter: "twitter.webp",
  linkedin: "linkedin.svg",
  googlecalendar: "googlecalendar.webp",
  github: "github.png",
  reddit: "reddit.svg",
  airtable: "airtable.svg",
  linear: "linear.svg",
  slack: "slack.svg",
  hubspot: "hubspot.svg",
  googletasks: "googletasks.webp",
  todoist: "todoist.svg",
  microsoft_teams: "microsoft_teams.svg",
  googlemeet: "googlemeet.webp",
  zoom: "zoom.svg",
  google_maps: "google_maps.webp",
  asana: "asana.svg",
  trello: "trello.svg",
  instagram: "instagram.svg",
  clickup: "clickup.svg",
  deepwiki: "deepwiki.webp",
  context7: "context7.png",
  hackernews: "hackernews.png",
  instacart: "instacart.png",
  yelp: "yelp.png",
  vercel: "vercel.svg",
  perplexity: "perplexity.png",
  figma: "figma.svg",
  posthog: "posthog.svg",
};

/** `INTEGRATION_LOGO_EXTERNAL_URLS` from the same file. */
const INTEGRATION_LOGO_EXTERNAL_URLS: Record<string, string> = {
  agentmail:
    "https://t0.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&fallback_opts=TYPE,SIZE,URL&url=http://agentmail.to&size=256",
  calcom: "https://www.google.com/s2/favicons?domain=cal.com&sz=128",
  calendly: "https://www.google.com/s2/favicons?domain=calendly.com&sz=128",
  outlook: "https://www.google.com/s2/favicons?domain=outlook.live.com&sz=128",
  jira: "https://www.google.com/s2/favicons?domain=jira.atlassian.com&sz=128",
  dropbox: "https://www.google.com/s2/favicons?domain=dropbox.com&sz=128",
};

const DEVICE_INTEGRATION_CATEGORY = "device";

const ICON_SIZE = 32;

const svgIcon = (
  h: IntegrationsH,
  paths: readonly string[],
  className: string,
  size = ICON_SIZE,
) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class(className)
    .children(paths.map((d) => h.path.key(d).attr("d", d)));

/** `AutoInvertIcon`'s `next/image` output, as a plain image. */
const imageIcon = (h: IntegrationsH, src: string, alt: string) =>
  src.toLowerCase().endsWith(".svg")
    ? h.img
        .attr("alt", alt)
        .attr("width", String(ICON_SIZE))
        .attr("height", String(ICON_SIZE))
        .attr("src", src)
        .class("aspect-square rounded-[18%] object-contain")
    : h.img
        .attr("alt", alt)
        .attr("width", String(ICON_SIZE * 3))
        .attr("height", String(ICON_SIZE * 3))
        .attr("src", src)
        .class("aspect-square rounded-[18%] object-contain")
        .style({ width: `${ICON_SIZE}px`, height: `${ICON_SIZE}px` });

const isRenderableIconSrc = (src: string): boolean => {
  const normalized = src.trim().toLowerCase();
  return (
    normalized.startsWith("/") ||
    normalized.startsWith("http://") ||
    normalized.startsWith("https://") ||
    normalized.startsWith("data:image/") ||
    normalized.startsWith("blob:")
  );
};

/** `IntegrationIcon` with `showBackground={false}` and `size={32}`. */
const integrationIcon = (h: IntegrationsH, integration: MyIntegration) => {
  const external = INTEGRATION_LOGO_EXTERNAL_URLS[integration.id];
  const file = INTEGRATION_LOGO_FILES[integration.id];
  const src = external ?? (file === undefined ? null : `/images/icons/${file}`);
  if (src !== null) {
    return imageIcon(h, src, `${integration.id} Icon`);
  }

  const componentIcon = COMPONENT_ICONS[integration.id];
  if (componentIcon !== undefined) {
    return svgIcon(h, componentIcon.paths, componentIcon.iconColor);
  }

  const iconUrl = integration.iconUrl;
  if (
    iconUrl !== null &&
    iconUrl !== undefined &&
    isRenderableIconSrc(iconUrl)
  ) {
    return imageIcon(h, iconUrl, `${integration.id} Icon`);
  }

  return svgIcon(
    h,
    integration.category === DEVICE_INTEGRATION_CATEGORY
      ? COMPUTER_PATHS
      : PACKAGE_OPEN_PATHS,
    "text-zinc-400",
  );
};

const chip = (
  h: IntegrationsH,
  color: keyof typeof CHIP_COLORS,
  label: string,
  extra = "",
) =>
  h.div
    .class(
      `${CHIP_BASE} ${CHIP_COLORS[color]}${extra === "" ? "" : ` ${extra}`}`,
    )
    .children(h.span.class(CHIP_CONTENT).children(label));

// ---------------------------------------------------------------------------
// The list.
// ---------------------------------------------------------------------------

const formatRelativeTime = (isoDate: string): string => {
  const diffMs = Date.now() - new Date(isoDate).getTime();
  const minute = 60_000;
  const hour = 3_600_000;
  const day = 86_400_000;

  const diffSecs = Math.floor(diffMs / 1000);
  const diffMins = Math.floor(diffMs / minute);
  const diffHours = Math.floor(diffMs / hour);
  const diffDays = Math.floor(diffMs / day);

  if (diffSecs < 60) return "just now";
  if (diffMins < 60)
    return `${diffMins} minute${diffMins === 1 ? "" : "s"} ago`;
  if (diffHours < 24)
    return `${diffHours} hour${diffHours === 1 ? "" : "s"} ago`;
  if (diffDays === 1) return "yesterday";
  if (diffDays < 7) return `${diffDays} days ago`;
  if (diffDays < 30)
    return `${Math.floor(diffDays / 7)} week${Math.floor(diffDays / 7) === 1 ? "" : "s"} ago`;
  if (diffDays < 365)
    return `${Math.floor(diffDays / 30)} month${Math.floor(diffDays / 30) === 1 ? "" : "s"} ago`;
  return `${Math.floor(diffDays / 365)} year${Math.floor(diffDays / 365) === 1 ? "" : "s"} ago`;
};

const connectButton = (
  h: IntegrationsH,
  state: ConnectionState,
  message: typeof IntegrationsMessage.Type,
) => {
  const needsAttention = state === "pending" || state === "expired";

  return h.button
    .attr("type", "button")
    .class(
      `${BUTTON_BASE} ${BUTTON_SM} ${
        needsAttention ? BUTTON_FLAT_WARNING : BUTTON_FLAT_PRIMARY
      }`,
    )
    .on("click", message)
    .children(
      needsAttention
        ? h.svg
            .attr("aria-hidden", "true")
            .attr("xmlns", "http://www.w3.org/2000/svg")
            .attr("width", "16")
            .attr("height", "16")
            .attr("viewBox", "0 0 24 24")
            .attr("fill", "currentColor")
            .attr("stroke", "none")
            .attr("stroke-width", "0")
            .attr("stroke-linecap", "round")
            .attr("stroke-linejoin", "round")
            .attrs({ focusable: "false" } as Record<string, string>)
            .children(REDO_PATHS.map((d) => h.path.key(d).attr("d", d)))
        : null,
      CONNECT_ACTION_LABEL[state],
    );
};

const INSTANCE_SETUP_BUTTON =
  "px-3 min-w-16 h-8 gap-2 rounded-small shrink-0 text-xs";

const instanceSetupNotice = (h: IntegrationsH, role: CurrentUser["role"]) => {
  if (role === "admin") {
    return h.a
      .attr("href", "/settings/integrations-setup")
      .class(`${BUTTON_BASE} ${BUTTON_FLAT_WARNING} ${INSTANCE_SETUP_BUTTON}`)
      .children("Set up");
  }

  return chip(h, "default", "Not set up here");
};

const integrationRow = (
  h: IntegrationsH,
  integration: MyIntegration,
  role: CurrentUser["role"],
) => {
  const state = connectionState(integration.status);
  const isConnected = state === "connected";
  const isAvailable =
    integration.source === "custom" || integration.available === true;
  const needsAttention = state === "pending" || state === "expired";
  const disconnectedAgo =
    state === "expired" && integration.expiredAt
      ? formatRelativeTime(integration.expiredAt)
      : null;
  const connectMessage =
    integration.authType === "bearer" && integration.requiresAuth === true
      ? IntegrationsMessage.PressedIntegration({ id: integration.id })
      : IntegrationsMessage.PressedConnect({ id: integration.id });

  return h.div
    .key(integration.id)
    .class(
      "flex min-h-16 items-center gap-4 overflow-hidden rounded-2xl bg-zinc-800/0 px-4 py-3 hover:bg-zinc-800 transition-colors duration-200",
    )
    .children(
      h.button
        .attr("type", "button")
        .class(
          "flex min-w-0 flex-1 cursor-pointer items-center gap-4 text-left",
        )
        .on(
          "click",
          IntegrationsMessage.PressedIntegration({ id: integration.id }),
        )
        .children(
          h.div.class("shrink-0").children(integrationIcon(h, integration)),
          h.div
            .class("flex min-w-0 flex-1 flex-col gap-0.5")
            .children(
              h.div.class("font-medium").children(integration.name),
              h.div
                .class("flex min-w-0 items-center gap-2")
                .children(
                  h.div
                    .class("truncate text-sm font-light text-zinc-400")
                    .children(integration.description),
                  disconnectedAgo === null
                    ? null
                    : h.span
                        .class("shrink-0 text-xs text-zinc-500")
                        .children(`Disconnected ${disconnectedAgo}`),
                ),
            ),
        ),
      h.div
        .class("shrink-0")
        .children(
          isConnected ? chip(h, "success", "Connected") : null,
          integration.instanceSetupRequired && !isConnected
            ? instanceSetupNotice(h, role)
            : null,
          (isAvailable || needsAttention) &&
            !isConnected &&
            !integration.instanceSetupRequired
            ? connectButton(h, state, connectMessage)
            : null,
        ),
    );
};

const integrationSection = (
  h: IntegrationsH,
  options: {
    readonly title: string;
    readonly integrations: readonly MyIntegration[];
    readonly chipColor?: "default" | "primary";
    readonly role: CurrentUser["role"];
  },
) => {
  if (options.integrations.length === 0) return null;

  return h.div
    .key(options.title)
    .class("mb-8")
    .children(
      h.div
        .class("mb-4 flex items-center gap-3 pl-4")
        .children(
          h.h2.class("text-base font-semibold").children(options.title),
          chip(
            h,
            options.chipColor ?? "default",
            String(options.integrations.length),
          ),
        ),
      h.div
        .class("flex flex-col gap-2")
        .children(
          options.integrations.map((integration) =>
            integrationRow(h, integration, options.role),
          ),
        ),
    );
};

const noIntegrationsFound = (
  h: IntegrationsH,
  searchQuery: string,
  selectedCategory: string,
) =>
  h.div
    .class("py-16 text-center space-y-2")
    .children(
      h.p
        .class("text-sm text-zinc-400")
        .children(
          searchQuery !== ""
            ? `No integrations found for "${searchQuery}"`
            : `No ${getCategoryLabel(selectedCategory).toLowerCase()} integrations found`,
        ),
      h.button
        .attr("type", "button")
        .class(`${BUTTON_BASE} ${BUTTON_SM} ${BUTTON_LIGHT_PRIMARY}`)
        .on("click", IntegrationsMessage.PressedClearFilters())
        .children("Clear filters"),
    );

const catalogEmpty = (h: IntegrationsH) =>
  h.div
    .class("py-16 text-center")
    .children(
      h.p.class("text-sm text-zinc-400").children("No integrations available"),
      h.p
        .class("mt-1 text-xs text-zinc-500")
        .children("Check back later for new integrations"),
    );

const skeletons = (h: IntegrationsH) =>
  h.div
    .class("flex flex-col gap-2")
    .children(
      ["int-a", "int-b", "int-c", "int-d", "int-e", "int-f"].map((key) =>
        h.div
          .key(key)
          .class(`${SKELETON_BASE} h-16 w-full rounded-2xl`)
          .children(h.div.class(SKELETON_CONTENT)),
      ),
    );

const categoryFilter = (
  h: IntegrationsH,
  categories: readonly string[],
  selectedCategory: string,
) =>
  h.div.class("flex flex-wrap gap-2").children(
    [ALL_CATEGORIES, ...categories].map((category) => {
      const selected = selectedCategory === category;
      return h.div
        .key(category)
        .attr("role", "button")
        .attr("tabindex", "0")
        .attr("aria-pressed", selected ? "true" : "false")
        .class(
          `${CATEGORY_CHIP} ${
            selected ? CHIP_COLORS.primarySolid : CHIP_COLORS.default
          } cursor-pointer transition-colors duration-200`,
        )
        .on("click", IntegrationsMessage.PressedCategory({ category }))
        .on("keydown", ({ key }) =>
          key === "Enter" || key === " "
            ? IntegrationsMessage.PressedCategory({ category })
            : undefined,
        )
        .children(
          h.span
            .class(CATEGORY_CHIP_CONTENT)
            .children(getCategoryLabel(category)),
        );
    }),
  );

const availableCategories = (
  integrations: readonly MyIntegration[],
  currentUserId: string,
): readonly string[] => {
  const unique = Array.from(
    new Set(integrations.map((integration) => integration.category)),
  );
  const sorted = sortCategories(unique);
  const hasCreatedByYou = integrations.some(
    (integration) =>
      integration.createdBy !== null &&
      integration.createdBy !== undefined &&
      integration.createdBy === currentUserId,
  );
  return hasCreatedByYou ? ["created_by_you", ...sorted] : sorted;
};

const listContent = (
  h: IntegrationsH,
  model: { readonly search: string; readonly category: string },
  integrations: readonly MyIntegration[],
  user: CurrentUser,
) => {
  const currentUserId = user.user_id ?? "";
  const role = user.role ?? undefined;
  const filtered = filterIntegrations(
    integrations,
    model.search,
    model.category,
  );
  const createdByYou = filtered.filter(
    (integration) =>
      integration.createdBy !== null &&
      integration.createdBy !== undefined &&
      integration.createdBy === currentUserId,
  );
  const featured = filtered.filter(
    (integration) =>
      integration.isFeatured === true && integration.available === true,
  );
  const isAllCategories = model.category === ALL_CATEGORIES;
  // React branches on the raw query for "is a search open" and on the trimmed
  // query for ordering, so a whitespace-only query keeps the alphabetical
  // order while hiding Featured.
  const hasSearch = model.search !== "";
  const searchActive = model.search.trim() !== "";
  const hasResults =
    model.category === "created_by_you"
      ? createdByYou.length > 0
      : filtered.length > 0;

  const showFilteredEmptyState = !hasResults && (hasSearch || !isAllCategories);
  const showCatalogEmptyState =
    !hasResults && !hasSearch && integrations.length === 0;
  const showFeatured = featured.length > 0 && !hasSearch && isAllCategories;
  const showCreatedByYou = createdByYou.length > 0 && isAllCategories;

  const categories = availableCategories(integrations, currentUserId).filter(
    (category) => category !== "created_by_you" && category !== "custom",
  );

  const orderedCategories = searchActive
    ? categories.toSorted((a, b) => {
        const aIndex = filtered.findIndex(
          (integration) => integration.category === a,
        );
        const bIndex = filtered.findIndex(
          (integration) => integration.category === b,
        );
        if (aIndex !== -1 && bIndex !== -1) return aIndex - bIndex;
        if (aIndex !== -1) return -1;
        if (bIndex !== -1) return 1;
        return 0;
      })
    : categories;

  const grouped = (category: string) => {
    const items = filtered.filter(
      (integration) => integration.category === category,
    );
    return searchActive ? items : items.toSorted(byConnectionStateThenName);
  };

  const selectedItems =
    model.category === "created_by_you"
      ? createdByYou
      : filtered.filter(
          (integration) => integration.category === model.category,
        );

  return h.div.children(
    showFilteredEmptyState
      ? noIntegrationsFound(h, model.search, model.category)
      : null,
    showCatalogEmptyState ? catalogEmpty(h) : null,
    showFeatured
      ? integrationSection(h, {
          title: "Featured",
          integrations: featured,
          chipColor: "primary",
          role,
        })
      : null,
    showCreatedByYou
      ? integrationSection(h, {
          title: "Created by You",
          integrations: createdByYou,
          role,
        })
      : null,
    isAllCategories
      ? orderedCategories.map((category) =>
          integrationSection(h, {
            title: getCategoryLabel(category),
            integrations: grouped(category),
            role,
          }),
        )
      : integrationSection(h, {
          title: getCategoryLabel(model.category),
          integrations: selectedItems,
          role,
        }),
  );
};

const IntegrationsPageDef = Html.component({
  name: "IntegrationsPage",
  model: Schema.Struct({ search: Schema.String, category: Schema.String }),
  message: IntegrationsMessage,
  queries: {
    integrations: { query: ListIntegrations, args: () => ({}) },
    statuses: { query: ListIntegrationStatuses, args: () => ({}) },
    currentUser: { query: GetCurrentUser, args: () => ({}) },
  },
});

export const IntegrationsPageNoDeps = IntegrationsPageDef.make({
  init: () => ({ search: "", category: ALL_CATEGORIES }),

  update: {
    UpdatedSearchQuery: ($, { query }) => $.evolve({ search: query }),
    PressedCategory: ($, { category }) => $.evolve({ category }),
    PressedClearFilters: ($) =>
      $.evolve({ search: "", category: ALL_CATEGORIES }).run(
        ClearHeaderSearch.make(),
      ),
    PressedIntegration: ($, { id }) => $.run(OpenIntegrationPanel.make({ id })),
    PressedConnect: ($, { id }) => $.run(ConnectIntegration.make({ id })),
    SucceededConnect: ($) => $.run(NotifyReactRefresh.make()),
    FailedConnect: ($) => $.model,
    RefreshRequested: ($) => $.run(RefreshIntegrations.make()),
  },

  subscriptions: () => [
    HtmlSubscription.onCustomEvent(INTEGRATIONS_SEARCH_EVENT, ({ detail }) =>
      typeof detail === "string"
        ? IntegrationsMessage.UpdatedSearchQuery({ query: detail })
        : undefined,
    ),
    HtmlSubscription.onCustomEvent(INTEGRATIONS_REFRESH_EVENT, () =>
      IntegrationsMessage.RefreshRequested(),
    ),
  ],

  view: (h, model) => {
    const statuses = AsyncResult.getOrElse(h.queries.statuses, () => ({
      statuses: NO_STATUSES,
    })).statuses;
    const user = AsyncResult.getOrElse(h.queries.currentUser, () => NO_USER);
    const currentUserId = user.user_id ?? "";

    const loaded = AsyncResult.match(h.queries.integrations, {
      onInitial: () => undefined,
      onFailure: () => [],
      onSuccess: ({ value }) => value,
    });

    const integrations =
      loaded === undefined ? [] : normalizeIntegrations(loaded, statuses);

    return h.div.children(
      h.div
        .class("mb-6")
        .children(
          categoryFilter(
            h,
            availableCategories(integrations, currentUserId),
            model.category,
          ),
        ),
      loaded === undefined
        ? skeletons(h)
        : listContent(h, model, integrations, user),
    );
  },
});

export const IntegrationsPage = IntegrationsPageNoDeps.pipe(
  Component.provide([
    ListIntegrations.layer,
    ListIntegrationStatuses.layer,
    GetCurrentUser.layer,
    OpenIntegrationPanel.layer,
    ClearHeaderSearch.layer,
    NotifyReactRefresh.layer,
    RefreshIntegrations.layer,
    ConnectIntegration.layer,
  ]),
);

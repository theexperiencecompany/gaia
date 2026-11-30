import { Mount, Query } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Effect, Queue, Schema, Stream } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import { fixtureRandom } from "./fixture";

/**
 * The integrations pill above the landing composer, ported from
 * apps/web/src/features/chat/components/composer/IntegrationsBanner.tsx.
 * It shows the catalog (not connection state), so a fresh account still sees
 * what GAIA can connect to, and the icon order is shuffled per mount.
 */

export const ChatIntegration = Schema.Struct({
  id: Schema.String,
  name: Schema.String,
});

export type ChatIntegration = typeof ChatIntegration.Type;

export const IntegrationSnapshot = Schema.Struct({
  integrations: Schema.optional(
    Schema.NullOr(
      Schema.Array(
        Schema.Struct({
          id: Schema.String,
          name: Schema.String,
          status: Schema.optional(Schema.NullOr(Schema.String)),
        }),
      ),
    ),
  ),
});

/** GET /integrations/me/snapshot, narrowed to the pill's fields. */
export class GetChatIntegrations extends Query.Service<GetChatIntegrations>()(
  "Chat/GetChatIntegrations",
  {
    success: IntegrationSnapshot,
    error: ApiError,
    staleTime: "1 minute",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request(
          "/integrations/me/snapshot",
          { method: "GET" },
          IntegrationSnapshot,
        );
    }),
  );
}

/** Catalog order: needs-attention first, then connected, then by name. */
const STATE_ORDER: Readonly<Record<string, number>> = {
  expired: 0,
  pending: 1,
  connected: 2,
  disconnected: 3,
};

const catalog = (
  snapshot: typeof IntegrationSnapshot.Type,
): readonly ChatIntegration[] =>
  (snapshot.integrations ?? [])
    .map((integration) => ({
      id: integration.id,
      name: integration.name,
      state: integration.status ?? "disconnected",
    }))
    .toSorted((left, right) => {
      const leftOrder = STATE_ORDER[left.state] ?? 3;
      const rightOrder = STATE_ORDER[right.state] ?? 3;
      if (leftOrder !== rightOrder) return leftOrder - rightOrder;
      return left.name.localeCompare(right.name);
    })
    .map(({ id, name }) => ({ id, name }));

/**
 * apps/web's shuffle, shared so both renderers consume the fixture's random
 * in the same order. A Fisher-Yates from the end, like lodash/shuffle.
 */
export const shuffleIntegrations = (
  integrations: readonly ChatIntegration[],
  random: () => number,
): readonly ChatIntegration[] => {
  const shuffled = [...integrations];
  for (let index = shuffled.length - 1; index > 0; index--) {
    const swap = Math.floor(random() * (index + 1));
    const current = shuffled[index] as ChatIntegration;
    shuffled[index] = shuffled[swap] as ChatIntegration;
    shuffled[swap] = current;
  }
  return shuffled;
};

export const integrationsFor = (
  snapshot: typeof IntegrationSnapshot.Type,
): readonly ChatIntegration[] =>
  shuffleIntegrations(catalog(snapshot), fixtureRandom());

// ---------------------------------------------------------------------------
// Icon fitting
// ---------------------------------------------------------------------------

// Width budget per icon: the 14px glyph plus the gap-1 (4px) between icons.
const ICON_STEP_PX = 18;
// Space the "+N" badge needs when not every icon fits.
const OVERFLOW_BADGE_PX = 30;

export const visibleIconCount = (width: number, total: number): number => {
  if (width <= 0) return total;
  const fitAll = Math.floor(width / ICON_STEP_PX);
  if (fitAll >= total) return total;
  const fitWithBadge = Math.floor((width - OVERFLOW_BADGE_PX) / ICON_STEP_PX);
  const canShowIconWithBadge = width >= ICON_STEP_PX + OVERFLOW_BADGE_PX;
  return Math.min(total, Math.max(canShowIconWithBadge ? 1 : 0, fitWithBadge));
};

/**
 * Reports how many icons fit whenever the strip resizes. The inner width is
 * read from the element itself, so the sidebar and viewport both count.
 */
export const MeasureIntegrationIcons = Mount.makeStream(
  "Chat/MeasureIntegrationIcons",
  { args: { total: Schema.Number } },
  (node: HTMLElement, args) =>
    Stream.callback<number>((queue) => {
      let last = -1;
      const emit = (): void => {
        const count = visibleIconCount(node.clientWidth, args.total);
        if (count === last) return;
        last = count;
        Queue.offerUnsafe(queue, count);
      };

      return Effect.gen(function* () {
        const observer =
          typeof ResizeObserver === "undefined"
            ? null
            : new ResizeObserver(() => emit());

        yield* Effect.acquireRelease(
          Effect.sync(() => {
            observer?.observe(node);
            return observer;
          }),
          (owned) => Effect.sync(() => owned?.disconnect()),
        );

        emit();

        yield* Effect.never;
      });
    }),
);

// ---------------------------------------------------------------------------
// Markup
// ---------------------------------------------------------------------------

/**
 * INTEGRATION_LOGO_FILES from libs/shared/ts/src/icons/integration-logos.ts.
 * The package cannot import `@shared`, so the table is copied like the
 * starter-prompt list is; every catalog id has an entry.
 */
const LOGO_FILES: Readonly<Record<string, string>> = {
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

const LOGO_URLS: Readonly<Record<string, string>> = {
  agentmail:
    "https://t0.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&fallback_opts=TYPE,SIZE,URL&url=http://agentmail.to&size=256",
  calcom: "https://www.google.com/s2/favicons?domain=cal.com&sz=128",
  calendly: "https://www.google.com/s2/favicons?domain=calendly.com&sz=128",
  outlook: "https://www.google.com/s2/favicons?domain=outlook.live.com&sz=128",
  jira: "https://www.google.com/s2/favicons?domain=jira.atlassian.com&sz=128",
  dropbox: "https://www.google.com/s2/favicons?domain=dropbox.com&sz=128",
};

const logoUrl = (id: string): string | null => {
  const external = LOGO_URLS[id];
  if (external !== undefined) return external;
  const file = LOGO_FILES[id];
  return file === undefined ? null : `/images/icons/${file}`;
};

const ICON_IMAGE_CLASS =
  "h-[14px] w-[14px] object-contain aspect-square rounded-[18%]";

/** apps/web/src/components/shared/icons.tsx's stroked ChevronRight. */
const ChevronRight = <Msg>(h: H<Msg>) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "18")
    .attr("height", "18")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "none")
    .attr("stroke", "currentColor")
    .attr("stroke-width", "2")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class("shrink-0")
    .children(h.path.attr("d", "m9 18 6-6-6-6"));

export const IntegrationsBanner = <Msg>(
  h: H<Msg>,
  integrations: readonly ChatIntegration[],
  visibleCount: number,
  onCount: (count: number) => Msg,
) => {
  if (integrations.length === 0) return null;
  const visible = integrations.slice(0, visibleCount);
  const overflow = integrations.length - visible.length;

  return h.div
    .class(
      "absolute -top-9 flex w-full justify-center pointer-events-none pb-10",
    )
    .children(
      h.button
        .attr("type", "button")
        .class(
          "flex w-[90%] items-center gap-3 rounded-full bg-zinc-800/40 pr-8 pl-8 pt-2 text-xs text-foreground-300 hover:bg-zinc-800/70 hover:text-zinc-400 transition pointer-events-auto cursor-pointer pb-14!",
        )
        .children(
          h.span
            .class("text-xs whitespace-nowrap shrink-0")
            .children("Connect your tools to GAIA"),
          h.div
            .class(
              "flex min-w-0 flex-1 items-center justify-end gap-1 overflow-hidden",
            )
            .onMount(
              MeasureIntegrationIcons({ total: integrations.length }).pipe(
                Mount.map(onCount),
              ),
            )
            .children(
              visible.map((integration) => {
                const src = logoUrl(integration.id);
                return h.div
                  .key(integration.id)
                  .attr("title", integration.name)
                  .class(
                    "shrink-0 opacity-60 transition duration-200 hover:scale-150 hover:rotate-6 hover:opacity-100",
                  )
                  .children(
                    src === null
                      ? null
                      : h.img
                          .attr("src", src)
                          .attr("alt", integration.name)
                          .attr("width", "42")
                          .attr("height", "42")
                          .style({ width: "14px", height: "14px" })
                          .class(ICON_IMAGE_CLASS),
                  );
              }),
              overflow > 0 && visible.length > 0
                ? h.div.class("text-xs ml-1 shrink-0").children(`+${overflow}`)
                : null,
            ),
          ChevronRight(h),
        ),
    );
};

/** The query's onChange: no integrations until the snapshot lands. */
export const integrationsFromResult = (
  result: AsyncResult.AsyncResult<typeof IntegrationSnapshot.Type, ApiError>,
): readonly ChatIntegration[] =>
  AsyncResult.match(result, {
    onInitial: (): readonly ChatIntegration[] => [],
    onFailure: (): readonly ChatIntegration[] => [],
    onSuccess: ({ value }) => integrationsFor(value),
  });

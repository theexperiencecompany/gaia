import { Command, Component, Query } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import { SettingsShell } from "./SettingsLayout";
import {
  type UsageActivity,
  UsageActivity as UsageActivitySchema,
  type UsageHistoryEntry,
  UsageHistoryEntry as UsageHistoryEntrySchema,
  UsageSummary as UsageSummarySchema,
} from "./usageData";
import { SettingsUsageMessage, SettingsUsageModel } from "./usageModel";
import { Section, UsageError, UsageSkeleton } from "./usageSections";

export { SettingsUsageMessage, SettingsUsageModel };

/**
 * `/settings/usage`, ported 1:1 from
 * `apps/web/src/features/settings/components/UsageSettings.tsx`,
 * `usage/UsageView.tsx`, `usage/DayByDay.tsx`, `usage/UsageHeatmap.tsx`,
 * `hooks/useUsage.ts` and `api/usageApi.ts`.
 *
 * Parity notes:
 *
 * - Every card, class and string comes from the React tree. The pill tabs are
 *   HeroUI's resolved `Tabs` DOM with the selected pill's background drawn on
 *   the tab button instead of HeroUI's measured cursor span, which is the same
 *   box without DOM measurement. The hero and Tools groups carry an
 *   `aria-label` React leaves off, the way `SettingsSelect` names its selects.
 * - Recharts is React-only, so the three chart surfaces are SVG built by
 *   `usageCharts.ts`. The viewBox, plot box, scales, monotone curves, bar
 *   rectangles, radial arc, axis labels and colors are the values Recharts
 *   2.15.4 renders for the same props; the gauge is 128×128, the trend 632×237
 *   and the day chart 440×112, the sizes the 672px settings column gives them.
 *   Which tick labels fit is measured from Inter's advance widths, the way
 *   Recharts measures the rendered text.
 * - Chart tooltips are hover overlays with React's tooltip markup, placed
 *   above the active point instead of Recharts' cursor-following wrapper; the
 *   heatmap's label rides on the cell's hover in CSS. Recharts' hover cursor
 *   line and bar band are not drawn.
 * - The token line keeps React's first comparison and the shuffle button; the
 *   six-second rotation is time-dependent, so it can never line up with a
 *   screenshot the way the resting state can.
 * - Not ported (React-only surface): the upgrade modal, the badge modal with
 *   its confetti and share card, the share-on-X button and the HeroUI
 *   tooltips (pace hint, feature descriptions).
 */

export class GetUsageSummary extends Query.Service<GetUsageSummary>()(
  "Settings/GetUsageSummary",
  {
    success: UsageSummarySchema,
    error: ApiError,
    // React lets this go stale after a minute and refetches on focus.
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request("/usage/summary", { method: "GET" }, UsageSummarySchema)
          .pipe(Effect.retry({ times: 2 }));
    }),
  );
}

export class GetUsageHistory extends Query.Service<GetUsageHistory>()(
  "Settings/GetUsageHistory",
  {
    success: Schema.Array(UsageHistoryEntrySchema),
    error: ApiError,
    staleTime: "5 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request(
            "/usage/history?days=30",
            { method: "GET" },
            Schema.Array(UsageHistoryEntrySchema),
          )
          .pipe(
            Effect.map((history) =>
              [...history].sort((a, b) => a.date.localeCompare(b.date)),
            ),
            Effect.retry({ times: 2 }),
          );
    }),
  );
}

export class GetUsageActivity extends Query.Service<GetUsageActivity>()(
  "Settings/GetUsageActivity",
  {
    success: UsageActivitySchema,
    error: ApiError,
    staleTime: "10 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request(
            "/usage/activity?days=365",
            { method: "GET" },
            UsageActivitySchema,
          )
          .pipe(Effect.retry({ times: 2 }));
    }),
  );
}

/** The error card's "Try again": React refetches the summary. */
export class RetryUsage extends Command.Service<RetryUsage>()(
  "Settings/RetryUsage",
  {
    invalidates: () => [GetUsageSummary],
  },
) {
  static readonly layer = this.toLayer(() => Effect.succeed(Component.noop));
}

const historyOf = (
  result: AsyncResult.AsyncResult<readonly UsageHistoryEntry[], ApiError>,
) =>
  AsyncResult.match(result, {
    onInitial: () => [] as readonly UsageHistoryEntry[],
    onFailure: () => [] as readonly UsageHistoryEntry[],
    onSuccess: ({ value }) => value,
  });

const activityOf = (result: AsyncResult.AsyncResult<UsageActivity, ApiError>) =>
  AsyncResult.match(result, {
    onInitial: () => undefined,
    onFailure: () => undefined,
    onSuccess: ({ value }) => value,
  });

const SettingsUsageDef = Html.component({
  name: "SettingsUsagePage",
  model: SettingsUsageModel,
  message: SettingsUsageMessage,
  queries: {
    summary: { query: GetUsageSummary, args: () => ({}) },
    history: { query: GetUsageHistory, args: () => ({}) },
    activity: { query: GetUsageActivity, args: () => ({}) },
  },
});

export const SettingsUsagePageNoDeps = SettingsUsageDef.make({
  init: () => ({
    heroWindow: null,
    toolsPeriod: "day",
    showAllTools: false,
    dayMetric: "actions",
    dayRange: "month",
    tokenLineIndex: 0,
    hoveredTrend: null,
    hoveredDay: null,
  }),

  update: {
    ChangedHeroWindow: ($, { window }) => $.evolve({ heroWindow: window }),
    ChangedToolsPeriod: ($, { period }) => $.evolve({ toolsPeriod: period }),
    PressedShowAll: ($) => $.evolve({ showAllTools: true }),
    PressedShowLess: ($) => $.evolve({ showAllTools: false }),
    // The token line's six-second rotation is time-dependent, so the port
    // keeps React's first comparison until the reader shuffles.
    ChangedDayMetric: ($, { metric }) =>
      $.evolve({
        dayMetric: metric,
        tokenLineIndex: metric === "tokens" ? 0 : $.model.tokenLineIndex,
      }),
    ChangedDayRange: ($, { range }) =>
      $.evolve({ dayRange: range, hoveredDay: null }),
    PressedShuffle: ($) =>
      $.evolve({ tokenLineIndex: $.model.tokenLineIndex + 1 }),
    HoveredTrend: ($, { index }) => $.evolve({ hoveredTrend: index }),
    UnhoveredTrend: ($) => $.evolve({ hoveredTrend: null }),
    HoveredDay: ($, { index }) => $.evolve({ hoveredDay: index }),
    UnhoveredDay: ($) => $.evolve({ hoveredDay: null }),
    RetriedUsage: ($) => $.run(RetryUsage.make()),
  },

  view: (h, model) =>
    SettingsShell(
      h,
      AsyncResult.match(h.queries.summary, {
        onInitial: () => UsageSkeleton(h),
        onFailure: () => UsageError(h),
        onSuccess: ({ value }) =>
          Section(
            h,
            model,
            value,
            historyOf(h.queries.history),
            activityOf(h.queries.activity),
          ),
      }),
    ),
});

export const SettingsUsagePage = SettingsUsagePageNoDeps.pipe(
  Component.provide([
    GetUsageSummary.layer,
    GetUsageHistory.layer,
    GetUsageActivity.layer,
    RetryUsage.layer,
  ]),
);

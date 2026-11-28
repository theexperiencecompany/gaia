import type { View } from "@effect/ui";
import { Command, Component, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import {
  SettingsChip,
  SettingsSkeleton,
  SettingsSwitch,
} from "./SettingsControls";
import {
  SettingsPage,
  SettingsRow,
  SettingsSection,
  SettingsShell,
} from "./SettingsLayout";

/**
 * `/settings/experimental`, ported 1:1 from
 * `apps/web/src/features/settings/components/ExperimentalFeaturesSettings.tsx`,
 * `ExperimentalFeatureRow.tsx`, `hooks/useFeatureFlags.ts` and
 * `api/featureFlagsApi.ts`.
 *
 * Parity notes:
 *
 * - The chip is `size="sm" variant="flat" color="warning"` and the switch is
 *   `size="sm"`, both rebuilt from `@heroui/theme`'s resolved classes in
 *   `SettingsControls`.
 * - `useFeatureToggle` flips the flag optimistically. The Model keeps the
 *   flipped value per key, and a failed PATCH drops that key, which is React's
 *   `setFlag(previousEnabled)` rollback. The run invalidates the list on exit,
 *   as `invalidateQueries` does after an error.
 * - React disables every switch while one mutation is pending; `isRunning`
 *   gives that same window.
 * - Not ported (React-only surface): the API layer's success/error toasts.
 */

export const FeatureFlag = Schema.Struct({
  available: Schema.Boolean,
  description: Schema.String,
  enabled: Schema.Boolean,
  key: Schema.String,
  label: Schema.String,
  stage: Schema.Literals(["experimental"]),
  unavailable_reason: Schema.NullOr(Schema.String),
});

export type FeatureFlag = typeof FeatureFlag.Type;

export const FeatureFlagList = Schema.Struct({
  features: Schema.Array(FeatureFlag),
});

export type FeatureFlagList = typeof FeatureFlagList.Type;

export const SettingsExperimentalModel = Schema.Struct({
  /** The flipped value per flag, live until its PATCH settles. */
  overrides: Schema.Record(Schema.String, Schema.Boolean),
});

export type SettingsExperimentalModel = typeof SettingsExperimentalModel.Type;

export const SettingsExperimentalMessage = UiSchema.TaggedEnum({
  ChangedFlag: { key: Schema.String, enabled: Schema.Boolean },
  SavedFlag: { key: Schema.String },
  FailedFlag: { key: Schema.String, message: Schema.String },
});

type SettingsExperimentalH = H<typeof SettingsExperimentalMessage.Type>;

/** `FEATURE_STAGE_LABELS` from `config/featureStages.ts`. */
const STAGE_LABELS: Record<FeatureFlag["stage"], string> = {
  experimental: "Experimental",
};

export class GetFeatureFlags extends Query.Service<GetFeatureFlags>()(
  "Settings/GetFeatureFlags",
  {
    success: FeatureFlagList,
    error: ApiError,
    staleTime: "0 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/features", { method: "GET" }, FeatureFlagList);
    }),
  );
}

export class SaveFeatureFlag extends Command.Service<SaveFeatureFlag>()(
  "Settings/SaveFeatureFlag",
  {
    args: { key: Schema.String, enabled: Schema.Boolean },
    success: SettingsExperimentalMessage,
    // React re-reads the list only after a failure; invalidating on every exit
    // keeps the server as the source of truth without a failed-only path.
    invalidates: () => [GetFeatureFlags],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ key, enabled }) =>
        api
          .request(
            `/features/${encodeURIComponent(key)}`,
            { method: "PATCH", body: JSON.stringify({ enabled }) },
            FeatureFlag,
          )
          .pipe(
            Effect.match({
              onSuccess: () => SettingsExperimentalMessage.SavedFlag({ key }),
              onFailure: (error: ApiError) =>
                SettingsExperimentalMessage.FailedFlag({
                  key,
                  message: error.message,
                }),
            }),
          );
    }),
  );
}

const Header = (h: SettingsExperimentalH) =>
  h.div.children(
    h.h2
      .class("text-lg font-medium text-white")
      .children("Experimental features"),
    h.p
      .class("mt-1 text-sm leading-relaxed text-zinc-400")
      .children(
        "Try what GAIA is still building. These can change, break on some tasks, or go away, and you can switch them off at any time.",
      ),
  );

const FeatureRow = (
  h: SettingsExperimentalH,
  model: SettingsExperimentalModel,
  feature: FeatureFlag,
) => {
  const enabled = model.overrides[feature.key] ?? feature.enabled;

  return SettingsRow(h, {
    label: feature.label,
    description: [
      feature.description,
      feature.unavailable_reason === null
        ? undefined
        : h.span
            .class("mt-1 block text-amber-400")
            .children(feature.unavailable_reason),
    ],
    children: [
      h.div.class("flex items-center gap-3").children(
        SettingsChip(h, STAGE_LABELS[feature.stage], "warning"),
        SettingsSwitch(h, {
          ariaLabel: `Turn ${feature.label} ${enabled ? "off" : "on"}`,
          selected: enabled,
          disabled: !feature.available || h.isRunning(SaveFeatureFlag),
          onChange: (next) =>
            SettingsExperimentalMessage.ChangedFlag({
              key: feature.key,
              enabled: next,
            }),
        }),
      ),
    ],
  });
};

const LoadingRow = (h: SettingsExperimentalH) =>
  h.div
    .class("flex items-center gap-4 px-4 py-3.5")
    .children(
      h.div
        .class("flex-1 space-y-2")
        .children(
          SettingsSkeleton(h, "h-3.5 w-40 rounded-lg"),
          SettingsSkeleton(h, "h-3 w-72 rounded-lg"),
        ),
      SettingsSkeleton(h, "h-5 w-9 rounded-full"),
    );

const Page = (
  h: SettingsExperimentalH,
  children: View.Input<typeof SettingsExperimentalMessage.Type, never>,
) => SettingsPage(h, [Header(h), SettingsSection(h, { children })]);

const SettingsExperimentalDef = Html.component({
  name: "SettingsExperimentalPage",
  model: SettingsExperimentalModel,
  message: SettingsExperimentalMessage,
  queries: {
    features: { query: GetFeatureFlags, args: () => ({}) },
  },
});

export const SettingsExperimentalPageNoDeps = SettingsExperimentalDef.make({
  init: () => ({ overrides: {} }),

  update: {
    ChangedFlag: ($, { key, enabled }) =>
      $.evolve({ overrides: { ...$.model.overrides, [key]: enabled } }).run(
        SaveFeatureFlag.make({ key, enabled }),
      ),
    // The server now holds the flipped value; keep painting it while the
    // invalidated list reloads.
    SavedFlag: ($) => $.model,
    // React rolls the one flag back and refetches the list.
    FailedFlag: ($, { key }) => {
      const overrides = { ...$.model.overrides };
      delete overrides[key];
      return $.evolve({ overrides });
    },
  },

  view: (h, model) =>
    SettingsShell(
      h,
      AsyncResult.match(h.queries.features, {
        // `useFeatureFlags` reports loading only until the first answer; the
        // header and the skeleton row are React's first paint.
        onInitial: () => Page(h, [LoadingRow(h)]),
        // A failed query leaves `data` undefined, so React's `isEmpty` is
        // false and the card paints with no rows.
        onFailure: () => Page(h, []),
        onSuccess: ({ value }) =>
          Page(
            h,
            value.features.length === 0
              ? [
                  SettingsRow(h, {
                    label: "Nothing to try right now",
                    description: "New experiments will show up here.",
                  }),
                ]
              : value.features.map((feature) => FeatureRow(h, model, feature)),
          ),
      }),
    ),
});

export const SettingsExperimentalPage = SettingsExperimentalPageNoDeps.pipe(
  Component.provide([GetFeatureFlags.layer, SaveFeatureFlag.layer]),
);

import { Command, Component, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import {
  BUTTON_BASE,
  BUTTON_DISABLED,
  BUTTON_FLAT_DANGER,
  BUTTON_FLAT_MUTED,
  BUTTON_FLAT_SM_ROUNDED_XL,
  BUTTON_MD,
  BUTTON_SM,
  INPUT_BASE_CLASS,
  INPUT_CLASS,
  INPUT_INNER_WRAPPER_CLASS,
  INPUT_MAIN_WRAPPER_CLASS,
  INPUT_WRAPPER_CUSTOM_BG_CLASS,
  SettingsChip,
  SettingsSelect,
} from "./SettingsControls";
import {
  SettingsPage,
  SettingsRow,
  SettingsSection,
  SettingsShell,
} from "./SettingsLayout";
import {
  getCurrentBrowserTimezone,
  getTimezoneList,
  normalizeTimezone,
} from "./timezone";

/**
 * `/settings/preferences`, ported 1:1 from
 * `apps/web/src/features/settings/components/PreferencesSettings.tsx` and
 * `HilApprovalMode.tsx`, with `ui/SettingsPage`, `ui/SettingsSection`,
 * `ui/SettingsRow`, `CustomResponseStyleInput` and `StatusIndicator` inlined.
 *
 * Parity notes:
 *
 * - Every class comes from the React tree; the HeroUI select, chip, button and
 *   input class lists are the ones `@heroui/theme` resolves for the same props
 *   (see `SettingsControls`).
 * - A select is the HeroUI trigger with a transparent native `<select>` over
 *   it, so the closed trigger matches pixel for pixel and the browser's own
 *   picker replaces HeroUI's popover.
 * - The debounce is two Commands: `WaitForPreferences` sleeps for React's one
 *   second (`mode: "switch"`, so an edit restarts it) and then `SavePreferences`
 *   sends both PATCHes, exactly as `debouncedUpdate` → `updatePreferences` →
 *   `updateTimezone` do. `saving` turns on when the wait elapses, not when the
 *   edit lands, so the controls keep React's disabled timing.
 * - Not ported (React-only surface): the success/error toasts, the timezone
 *   "Auto Detect" toast, and the Clear Chat History/sign-out confirmation
 *   dialogs. "Clear All" and "Open Integrations" are painted; the latter is an
 *   anchor so it still navigates.
 */

export const HilMode = Schema.Literals(["always_allow", "always_ask", "auto"]);

export type HilMode = typeof HilMode.Type;

/** The subset of `GET /user/me` this page reads. */
export const SettingsPreferencesUser = Schema.Struct({
  timezone: Schema.optionalKey(Schema.NullOr(Schema.String)),
  onboarding: Schema.optionalKey(
    Schema.Struct({
      preferences: Schema.optionalKey(
        Schema.Struct({
          profession: Schema.optionalKey(Schema.NullOr(Schema.String)),
          response_style: Schema.optionalKey(Schema.NullOr(Schema.String)),
        }),
      ),
    }),
  ),
});

export type SettingsPreferencesUser = typeof SettingsPreferencesUser.Type;

const NO_PREFERENCES: SettingsPreferencesUser = {};

export const SettingsPreferencesModel = Schema.Struct({
  profession: Schema.String,
  responseStyle: Schema.String,
  timezone: Schema.String,
  savedProfession: Schema.String,
  savedResponseStyle: Schema.String,
  savedTimezone: Schema.String,
  hilMode: HilMode,
  /** The mode before the in-flight change; React's cache keeps it. */
  previousHilMode: HilMode,
  saving: Schema.Boolean,
  unsaved: Schema.Boolean,
});

export type SettingsPreferencesModel = typeof SettingsPreferencesModel.Type;

export const SettingsPreferencesMessage = UiSchema.TaggedEnum({
  /** `GET /user/me` answered; React's effect copies it into local state. */
  SyncedPreferences: {
    profession: Schema.String,
    responseStyle: Schema.String,
    timezone: Schema.String,
  },
  /** `GET /approvals/preferences` answered. */
  SyncedHilMode: { mode: HilMode },
  /** A query settled without a value; the Model already holds what to show. */
  NothingChanged: {},
  ChangedProfession: { profession: Schema.String },
  ChangedTimezone: { timezone: Schema.String },
  ChangedResponseStyle: { responseStyle: Schema.String },
  PressedAutoDetectTimezone: {},
  PreferencesDebounceElapsed: {},
  SucceededSavePreferences: {
    profession: Schema.String,
    responseStyle: Schema.String,
    timezone: Schema.String,
  },
  FailedSavePreferences: { message: Schema.String },
  ChangedHilMode: { mode: HilMode },
  SucceededSaveHilMode: {},
  FailedSaveHilMode: { message: Schema.String },
});

type SettingsPreferencesMessage = typeof SettingsPreferencesMessage.Type;
type SettingsPreferencesH = H<SettingsPreferencesMessage>;

/**
 * The response style choices, by the textValue the trigger shows. React's
 * popover also renders each option's description under its title; the native
 * picker shows only the textValue, so those descriptions are not carried here.
 */
const RESPONSE_STYLE_OPTIONS = [
  { value: "brief", label: "Brief" },
  { value: "detailed", label: "Detailed" },
  { value: "casual", label: "Casual" },
  { value: "professional", label: "Professional" },
  { value: "other", label: "Other" },
] as const;

const PROFESSION_OPTIONS = [
  { value: "student", label: "Student" },
  { value: "developer", label: "Software Developer" },
  { value: "designer", label: "Designer" },
  { value: "manager", label: "Manager" },
  { value: "entrepreneur", label: "Entrepreneur" },
  { value: "consultant", label: "Consultant" },
  { value: "researcher", label: "Researcher" },
  { value: "teacher", label: "Teacher" },
  { value: "writer", label: "Writer" },
  { value: "analyst", label: "Analyst" },
  { value: "engineer", label: "Engineer" },
  { value: "marketer", label: "Marketer" },
  { value: "other", label: "Other" },
] as const;

const HIL_MODES = [
  {
    key: "always_allow",
    label: "Allow always",
    description: "Never ask. Run every action.",
  },
  {
    key: "always_ask",
    label: "Always ask",
    description: "Approve before GAIA sends, deletes, or posts.",
  },
  {
    key: "auto",
    label: "Auto",
    description: "Run what you asked for; ask when it's unclear.",
  },
] as const;

const isHilMode = (value: string): value is HilMode =>
  HIL_MODES.some((mode) => mode.key === value);

const knowsResponseStyle = (value: string) =>
  RESPONSE_STYLE_OPTIONS.some((option) => option.value === value);

const preferencesOf = (user: SettingsPreferencesUser) => ({
  profession: user.onboarding?.preferences?.profession ?? "",
  responseStyle: user.onboarding?.preferences?.response_style ?? "",
  timezone: normalizeTimezone(user.timezone ?? ""),
});

/** `useCurrentUser()`'s frozen all-empty record: what the page paints first. */
const initialPreferences = () => preferencesOf(NO_PREFERENCES);

export class GetSettingsPreferences extends Query.Service<GetSettingsPreferences>()(
  "Settings/GetPreferences",
  {
    // React's `useCurrentUser` never restales: the save path patches it.
    success: SettingsPreferencesUser,
    error: ApiError,
    staleTime: "Infinity",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request("/user/me", { method: "GET" }, SettingsPreferencesUser);
    }),
  );
}

/** `GET /approvals/preferences`; the page reads only `mode`. */
export class GetHilPreferences extends Query.Service<GetHilPreferences>()(
  "Settings/GetHilPreferences",
  {
    success: Schema.Struct({ mode: HilMode }),
    error: ApiError,
    staleTime: "Infinity",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request(
          "/approvals/preferences",
          { method: "GET" },
          Schema.Struct({ mode: HilMode }),
        );
    }),
  );
}

/** React's one-second `setTimeout`; a new edit switches this run off. */
export class WaitForPreferences extends Command.Service<WaitForPreferences>()(
  "Settings/WaitForPreferences",
  {
    success: SettingsPreferencesMessage,
    mode: "switch",
  },
) {
  static readonly layer = this.toLayer(() =>
    Effect.sleep("1 second").pipe(
      Effect.as(SettingsPreferencesMessage.PreferencesDebounceElapsed()),
    ),
  );
}

export class SavePreferences extends Command.Service<SavePreferences>()(
  "Settings/SavePreferences",
  {
    args: {
      profession: Schema.String,
      responseStyle: Schema.String,
      timezone: Schema.String,
      previousTimezone: Schema.String,
    },
    success: SettingsPreferencesMessage,
    invalidates: () => [GetSettingsPreferences],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({
        profession,
        responseStyle,
        timezone,
        previousTimezone,
      }: {
        readonly profession: string;
        readonly responseStyle: string;
        readonly timezone: string;
        readonly previousTimezone: string;
      }) =>
        Effect.gen(function* () {
          // Empty strings are sent as-is and normalized to "cleared" server-side.
          const saved = yield* api.request(
            "/onboarding/preferences",
            {
              method: "PATCH",
              body: JSON.stringify({
                profession,
                response_style: responseStyle,
              }),
            },
            Schema.Struct({ success: Schema.Boolean }),
          );

          if (!saved.success) {
            return yield* Effect.fail(
              new ApiError({
                status: 200,
                message: "Failed to save preferences",
              }),
            );
          }

          // React sends the timezone only when it moved since the last save.
          if (timezone !== previousTimezone) {
            yield* api.request(
              "/user/timezone",
              {
                method: "PATCH",
                body: new URLSearchParams({ timezone }).toString(),
                headers: {
                  "content-type": "application/x-www-form-urlencoded",
                },
              },
              Schema.Struct({ success: Schema.Boolean }),
            );
          }

          return SettingsPreferencesMessage.SucceededSavePreferences({
            profession,
            responseStyle,
            timezone,
          });
        }).pipe(
          Effect.match({
            onSuccess: (message) => message,
            onFailure: (error) =>
              SettingsPreferencesMessage.FailedSavePreferences({
                message: error.message,
              }),
          }),
        );
    }),
  );
}

export class SaveHilMode extends Command.Service<SaveHilMode>()(
  "Settings/SaveHilMode",
  {
    args: { mode: HilMode },
    success: SettingsPreferencesMessage,
    invalidates: () => [GetHilPreferences],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ mode }) =>
        api
          .request(
            "/approvals/preferences",
            { method: "PUT", body: JSON.stringify({ mode }) },
            Schema.Struct({ mode: HilMode }),
          )
          .pipe(
            Effect.match({
              onSuccess: () =>
                SettingsPreferencesMessage.SucceededSaveHilMode(),
              onFailure: (error) =>
                SettingsPreferencesMessage.FailedSaveHilMode({
                  message: error.message,
                }),
            }),
          );
    }),
  );
}

const customResponseStyleInput = (
  h: SettingsPreferencesH,
  model: SettingsPreferencesModel,
) =>
  h.div.class("space-y-1").children(
    h.div
      .class(
        `${INPUT_BASE_CLASS}${
          model.saving ? " opacity-disabled pointer-events-none" : ""
        }`,
      )
      .attr("data-has-label", "false")
      .attr("data-has-value", model.responseStyle === "" ? "false" : "true")
      .children(
        h.div.class(INPUT_MAIN_WRAPPER_CLASS).children(
          h.div
            .class(
              `${INPUT_WRAPPER_CUSTOM_BG_CLASS}${
                model.saving ? " pointer-events-none" : ""
              }`,
            )
            .children(
              h.div.class(INPUT_INNER_WRAPPER_CLASS).children(
                h.input
                  .attr("type", "text")
                  .attr(
                    "placeholder",
                    "Describe your preferred response style...",
                  )
                  .attr("aria-label", "Custom response style")
                  .value(model.responseStyle)
                  .disabled(model.saving)
                  .class(`${INPUT_CLASS} bg-zinc-800/50 min-h-[36px] text-sm`)
                  .on("input", ({ value }) =>
                    SettingsPreferencesMessage.ChangedResponseStyle({
                      responseStyle: value,
                    }),
                  ),
              ),
            ),
        ),
      ),
  );

const StatusIndicator = (
  h: SettingsPreferencesH,
  model: SettingsPreferencesModel,
) =>
  h.div
    .class("text-center")
    .children(
      h.p
        .class("text-xs text-zinc-500")
        .children(
          model.saving
            ? "Saving preferences..."
            : model.unsaved
              ? "Unsaved changes"
              : "All changes saved",
        ),
    );

const SettingsPreferencesSection = (
  h: SettingsPreferencesH,
  model: SettingsPreferencesModel,
  hilMode: HilMode,
  hilLoading: boolean,
) =>
  SettingsPage(h, [
    SettingsSection(h, {
      title: "Identity",
      children: [
        SettingsRow(h, {
          label: "Profession",
          stacked: true,
          children: [
            SettingsSelect(h, {
              ariaLabel: "Profession",
              placeholder: "Select your profession",
              value: model.profession,
              items: PROFESSION_OPTIONS,
              disabled: model.saving,
              onSelect: (profession) =>
                SettingsPreferencesMessage.ChangedProfession({ profession }),
            }),
          ],
        }),
        SettingsRow(h, {
          label: "Timezone",
          description: `Current time: ${getCurrentBrowserTimezone().currentTime}`,
          stacked: true,
          children: [
            h.div.class("flex items-center gap-2").children(
              h.button
                .attr("type", "button")
                .disabled(model.saving)
                .class(
                  `${BUTTON_BASE} ${BUTTON_SM} ${BUTTON_FLAT_MUTED} ${
                    model.saving ? BUTTON_DISABLED : ""
                  }`,
                )
                .on(
                  "click",
                  SettingsPreferencesMessage.PressedAutoDetectTimezone(),
                )
                .children("Auto Detect"),
              SettingsSelect(h, {
                ariaLabel: "Timezone",
                placeholder: "Select your timezone",
                value: model.timezone,
                items: getTimezoneList().map((zone) => ({
                  value: zone.value,
                  label: zone.formattedLabel,
                })),
                disabled: model.saving,
                // React falls back to UTC when the pick is empty.
                onSelect: (timezone) =>
                  SettingsPreferencesMessage.ChangedTimezone({
                    timezone: timezone === "" ? "UTC" : timezone,
                  }),
              }),
            ),
          ],
        }),
      ],
    }),
    SettingsSection(h, {
      title: "Conversation",
      children: [
        SettingsRow(h, {
          label: "Response Style",
          stacked: true,
          children: [
            SettingsSelect(h, {
              ariaLabel: "Response Style",
              placeholder: "Select response style",
              // An unknown (custom) style shows "Other", as React does.
              value:
                model.responseStyle === ""
                  ? ""
                  : knowsResponseStyle(model.responseStyle)
                    ? model.responseStyle
                    : "other",
              items: RESPONSE_STYLE_OPTIONS.map((style) => ({
                value: style.value,
                label: style.label,
              })),
              disabled: model.saving,
              onSelect: (responseStyle) =>
                SettingsPreferencesMessage.ChangedResponseStyle({
                  // Picking "Other" stores React's "custom" sentinel.
                  responseStyle:
                    responseStyle === "other" ? "custom" : responseStyle,
                }),
            }),
            model.responseStyle !== "" &&
            !knowsResponseStyle(model.responseStyle)
              ? customResponseStyleInput(h, model)
              : undefined,
          ],
        }),
      ],
    }),
    SettingsSection(h, {
      title: "Approvals",
      titleAccessory: SettingsChip(h, "Beta"),
      description:
        "Choose when GAIA checks with you before destructive actions.",
      children: [
        SettingsRow(h, {
          label: "Approval mode",
          description: HIL_MODES.find((mode) => mode.key === hilMode)
            ?.description,
          children: [
            SettingsSelect(h, {
              ariaLabel: "Approval mode",
              placeholder: "Select approval mode",
              size: "sm",
              className: "w-48",
              value: hilMode,
              items: HIL_MODES.map((mode) => ({
                value: mode.key,
                label: mode.label,
              })),
              disabled: hilLoading || h.isRunning(SaveHilMode),
              onSelect: (value) =>
                SettingsPreferencesMessage.ChangedHilMode({
                  mode: isHilMode(value) ? value : model.hilMode,
                }),
            }),
          ],
        }),
        SettingsRow(h, {
          label: "Per-tool approvals",
          description:
            "Force a specific tool to always ask, in each integration's tool list.",
          children: [
            h.a
              .attr("href", "/integrations")
              .class(`${BUTTON_BASE} ${BUTTON_SM} ${BUTTON_FLAT_SM_ROUNDED_XL}`)
              .children("Open Integrations"),
          ],
        }),
      ],
    }),
    SettingsSection(h, {
      children: [
        SettingsRow(h, {
          label: "Clear Chat History",
          description:
            "Permanently delete all your conversations and chat history",
          variant: "danger",
          children: [
            h.button
              .attr("type", "button")
              .class(`${BUTTON_BASE} ${BUTTON_MD} ${BUTTON_FLAT_DANGER}`)
              .children("Clear All"),
          ],
        }),
      ],
    }),
    StatusIndicator(h, model),
  ]);

const SettingsPreferencesDef = Html.component({
  name: "SettingsPreferencesPage",
  model: SettingsPreferencesModel,
  message: SettingsPreferencesMessage,
  queries: {
    preferences: {
      query: GetSettingsPreferences,
      args: () => ({}),
      onChange: (result) =>
        AsyncResult.match(result, {
          onInitial: () => SettingsPreferencesMessage.NothingChanged(),
          onFailure: () => SettingsPreferencesMessage.NothingChanged(),
          onSuccess: ({ value }) =>
            SettingsPreferencesMessage.SyncedPreferences(preferencesOf(value)),
        }),
    },
    hil: {
      query: GetHilPreferences,
      args: () => ({}),
      onChange: (result) =>
        AsyncResult.match(result, {
          onInitial: () => SettingsPreferencesMessage.NothingChanged(),
          onFailure: () => SettingsPreferencesMessage.NothingChanged(),
          onSuccess: ({ value }) =>
            SettingsPreferencesMessage.SyncedHilMode({ mode: value.mode }),
        }),
    },
  },
});

const save = ($: { readonly model: SettingsPreferencesModel }) =>
  SavePreferences.make({
    profession: $.model.profession,
    responseStyle: $.model.responseStyle,
    timezone: $.model.timezone,
    previousTimezone: $.model.savedTimezone,
  });

export const SettingsPreferencesPageNoDeps = SettingsPreferencesDef.make({
  init: () => {
    const preferences = initialPreferences();
    return {
      ...preferences,
      savedProfession: preferences.profession,
      savedResponseStyle: preferences.responseStyle,
      savedTimezone: preferences.timezone,
      hilMode: "always_allow",
      previousHilMode: "always_allow",
      saving: false,
      unsaved: false,
    };
  },

  update: {
    SyncedPreferences: ($, { profession, responseStyle, timezone }) =>
      $.evolve({
        profession,
        responseStyle,
        timezone,
        savedProfession: profession,
        savedResponseStyle: responseStyle,
        savedTimezone: timezone,
      }),
    SyncedHilMode: ($, { mode }) => $.evolve({ hilMode: mode }),
    NothingChanged: ($) => $.model,

    ChangedProfession: ($, { profession }) =>
      $.evolve({ profession, unsaved: true }).run(WaitForPreferences.make()),
    ChangedTimezone: ($, { timezone }) =>
      $.evolve({ timezone, unsaved: true }).run(WaitForPreferences.make()),
    ChangedResponseStyle: ($, { responseStyle }) =>
      $.evolve({ responseStyle, unsaved: true }).run(WaitForPreferences.make()),
    PressedAutoDetectTimezone: ($) =>
      $.evolve({
        timezone: getCurrentBrowserTimezone().value,
        unsaved: true,
      }).run(WaitForPreferences.make()),

    PreferencesDebounceElapsed: ($) =>
      $.evolve({ saving: true, unsaved: false }).run(save($)),
    SucceededSavePreferences: ($, { profession, responseStyle, timezone }) =>
      $.evolve({
        saving: false,
        savedProfession: profession,
        savedResponseStyle: responseStyle,
        savedTimezone: timezone,
      }),
    // React rolls the controls back to the last saved values and re-marks the
    // edit as unsaved.
    FailedSavePreferences: ($) =>
      $.evolve({
        saving: false,
        unsaved: true,
        profession: $.model.savedProfession,
        responseStyle: $.model.savedResponseStyle,
        timezone: $.model.savedTimezone,
      }),

    ChangedHilMode: ($, { mode }) =>
      mode === $.model.hilMode
        ? $.model
        : $.evolve({ previousHilMode: $.model.hilMode, hilMode: mode }).run(
            SaveHilMode.make({ mode }),
          ),
    SucceededSaveHilMode: ($) => $.model,
    // React leaves its cache untouched on a failed mutation.
    FailedSaveHilMode: ($) => $.evolve({ hilMode: $.model.previousHilMode }),
  },

  view: (h, model) =>
    SettingsShell(
      h,
      SettingsPreferencesSection(
        h,
        model,
        model.hilMode,
        AsyncResult.isInitial(h.queries.hil),
      ),
    ),
});

export const SettingsPreferencesPage = SettingsPreferencesPageNoDeps.pipe(
  Component.provide([
    GetSettingsPreferences.layer,
    GetHilPreferences.layer,
    WaitForPreferences.layer,
    SavePreferences.layer,
    SaveHilMode.layer,
  ]),
);

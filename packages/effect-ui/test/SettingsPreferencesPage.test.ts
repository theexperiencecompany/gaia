import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  SaveHilMode,
  SavePreferences,
  SettingsPreferencesMessage,
  SettingsPreferencesPageNoDeps,
  WaitForPreferences,
} from "../src/pages/settings/SettingsPreferencesPage";
import { getCurrentBrowserTimezone } from "../src/pages/settings/timezone";

/** `useCurrentUser()`'s record once `GET /user/me` has answered. */
const user = {
  timezone: "UTC",
  onboarding: {
    preferences: { profession: "developer", response_style: "brief" },
  },
};

const hil = { mode: "always_allow" as const };

/** `init`'s Model, so `given` replaces it with the same one. */
const initialModel = {
  profession: "",
  responseStyle: "",
  timezone: "UTC",
  savedProfession: "",
  savedResponseStyle: "",
  savedTimezone: "UTC",
  hilMode: "always_allow" as const,
  previousHilMode: "always_allow" as const,
  saving: false,
  unsaved: false,
};

/** The Model React's effect leaves after copying `user` in. */
const loadedModel = {
  ...initialModel,
  profession: "developer",
  responseStyle: "brief",
  savedProfession: "developer",
  savedResponseStyle: "brief",
};

/** The value span of one select trigger, by the field it belongs to. */
const shownIn = (trigger: Locator.Locator, text: string) =>
  Locator.inside(trigger, Locator.text(text));

const trigger = Locator.attr("data-slot", "trigger");

it.effect("the loaded preferences render every section React draws", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsPreferencesPageNoDeps, {});
    scene.given(loadedModel, { preferences: user, hil });

    scene.expect(HtmlLocator.role("region", { name: "Identity" })).toExist();
    scene
      .expect(HtmlLocator.role("region", { name: "Conversation" }))
      .toExist();
    scene.expect(HtmlLocator.role("region", { name: "Approvals" })).toExist();

    // The profession select shows its selected label, not the placeholder.
    scene
      .expect(shownIn(trigger, "Software Developer"))
      .toHaveText("Software Developer");
    scene.expect(shownIn(trigger, "Brief")).toHaveText("Brief");

    // The timezone select shows `getTimezoneList()`'s formatted label.
    scene
      .expect(shownIn(trigger, "UTC (UTC+00:00) - "))
      .toHaveText(/^UTC \(UTC\+00:00\) - \d{2}:\d{2}$/);

    scene.expect(Locator.text("Beta")).toExist();
    scene
      .expect(
        Locator.text(
          "Choose when GAIA checks with you before destructive actions.",
        ),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("link", { name: "Open Integrations" }))
      .toHaveAttribute("href", "/integrations");
    scene.expect(Locator.text("All changes saved")).toExist();
  }),
);

it.effect("an empty user paints the placeholders and UTC", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsPreferencesPageNoDeps, {});
    scene.given(initialModel, { preferences: {}, hil });

    scene.expect(shownIn(trigger, "Select your profession")).toExist();
    scene.expect(shownIn(trigger, "Select response style")).toExist();
    scene.expect(shownIn(trigger, "UTC (UTC+00:00) - ")).toExist();
    // The custom response-style input is not drawn for an empty style.
    scene
      .expect(
        HtmlLocator.placeholder("Describe your preferred response style..."),
      )
      .toBeAbsent();
  }),
);

it.effect(
  "an edit waits a second, then saves both the preferences and the timezone",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(SettingsPreferencesPageNoDeps, {});
      story.loaded("preferences", user).loaded("hil", hil);
      assert.deepStrictEqual(story.model, loadedModel);

      story.send(
        SettingsPreferencesMessage.ChangedProfession({
          profession: "designer",
        }),
      );
      // During the debounce React shows unsaved changes, not the save state.
      assert.isTrue(story.model.unsaved);
      assert.isFalse(story.model.saving);
      story.expectExact(WaitForPreferences);

      story.resolve(
        WaitForPreferences,
        SettingsPreferencesMessage.PreferencesDebounceElapsed(),
      );
      assert.isTrue(story.model.saving);
      assert.isFalse(story.model.unsaved);
      story.expectExact(SavePreferences);
      assert.deepStrictEqual(story.pending[0]?.command.args, {
        profession: "designer",
        responseStyle: "brief",
        timezone: "UTC",
        previousTimezone: "UTC",
      });

      story.resolve(
        SavePreferences,
        SettingsPreferencesMessage.SucceededSavePreferences({
          profession: "designer",
          responseStyle: "brief",
          timezone: "UTC",
        }),
      );
      assert.isFalse(story.model.saving);
      assert.strictEqual(story.model.profession, "designer");
      assert.strictEqual(story.model.savedProfession, "designer");
    }),
);

it.effect("a changed timezone rides along with the preference save", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SettingsPreferencesPageNoDeps, {});
    story.loaded("preferences", user).loaded("hil", hil);

    story
      .send(
        SettingsPreferencesMessage.ChangedTimezone({
          timezone: "Asia/Kolkata",
        }),
      )
      .resolve(
        WaitForPreferences,
        SettingsPreferencesMessage.PreferencesDebounceElapsed(),
      )
      .expectExact(SavePreferences);

    assert.deepStrictEqual(story.pending[0]?.command.args, {
      profession: "developer",
      responseStyle: "brief",
      timezone: "Asia/Kolkata",
      previousTimezone: "UTC",
    });

    story.resolve(
      SavePreferences,
      SettingsPreferencesMessage.SucceededSavePreferences({
        profession: "developer",
        responseStyle: "brief",
        timezone: "Asia/Kolkata",
      }),
    );
  }),
);

it.effect("an auto-detected timezone schedules the same save", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SettingsPreferencesPageNoDeps, {});
    story.loaded("preferences", user).loaded("hil", hil);

    story
      .send(SettingsPreferencesMessage.PressedAutoDetectTimezone())
      .expectExact(WaitForPreferences);
    assert.isTrue(story.model.unsaved);
    // The Model holds the browser's zone, whatever the machine reports.
    assert.strictEqual(story.model.timezone, getCurrentBrowserTimezone().value);

    story
      .resolve(
        WaitForPreferences,
        SettingsPreferencesMessage.PreferencesDebounceElapsed(),
      )
      .expectExact(SavePreferences);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      profession: "developer",
      responseStyle: "brief",
      timezone: getCurrentBrowserTimezone().value,
      previousTimezone: "UTC",
    });
    story.resolve(
      SavePreferences,
      SettingsPreferencesMessage.SucceededSavePreferences({
        profession: "developer",
        responseStyle: "brief",
        timezone: story.model.timezone,
      }),
    );
  }),
);

it.effect("a failed save rolls the controls back to the last save", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SettingsPreferencesPageNoDeps, {});
    story.loaded("preferences", user).loaded("hil", hil);

    story
      .send(
        SettingsPreferencesMessage.ChangedProfession({
          profession: "designer",
        }),
      )
      .resolve(
        WaitForPreferences,
        SettingsPreferencesMessage.PreferencesDebounceElapsed(),
      )
      .resolve(
        SavePreferences,
        SettingsPreferencesMessage.FailedSavePreferences({ message: "boom" }),
      );

    assert.deepStrictEqual(story.model, {
      ...loadedModel,
      unsaved: true,
    });
  }),
);

it.effect("the controls are disabled and dimmed while a save runs", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsPreferencesPageNoDeps, {});
    scene.given({ ...loadedModel, saving: true }, { preferences: user, hil });

    scene
      .expect(HtmlLocator.role("combobox", { name: "Profession" }))
      .toBeDisabled();
    scene
      .expect(HtmlLocator.role("combobox", { name: "Timezone" }))
      .toBeDisabled();
    scene
      .expect(HtmlLocator.role("combobox", { name: "Response Style" }))
      .toBeDisabled();
    scene
      .expect(HtmlLocator.role("button", { name: "Auto Detect" }))
      .toBeDisabled();
    scene.expect(Locator.text("Saving preferences...")).toExist();
  }),
);

it.effect("changing a select issues the wait, then the save", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsPreferencesPageNoDeps, {});
    scene.given(loadedModel, { preferences: user, hil });

    scene
      .change(HtmlLocator.role("combobox", { name: "Profession" }), "designer")
      .expectExact(WaitForPreferences)
      .resolve(
        WaitForPreferences,
        SettingsPreferencesMessage.PreferencesDebounceElapsed(),
      )
      .expectExact(SavePreferences);

    assert.deepStrictEqual(scene.pending[0]?.command.args, {
      profession: "designer",
      responseStyle: "brief",
      timezone: "UTC",
      previousTimezone: "UTC",
    });

    scene.resolve(
      SavePreferences,
      SettingsPreferencesMessage.SucceededSavePreferences({
        profession: "designer",
        responseStyle: "brief",
        timezone: "UTC",
      }),
    );
  }),
);

it.effect("a custom response style shows Other plus the free-text input", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsPreferencesPageNoDeps, {});
    const custom = {
      ...loadedModel,
      responseStyle: "custom",
      savedResponseStyle: "custom",
    };
    scene.given(custom, { preferences: user, hil });

    scene.expect(shownIn(trigger, "Other")).toHaveText("Other");
    const input = HtmlLocator.placeholder(
      "Describe your preferred response style...",
    );
    scene.expect(input).toHaveValue("custom");

    scene.type(input, "Very brief").expectExact(WaitForPreferences);
    scene.expect(input).toHaveValue("Very brief");

    scene
      .resolve(
        WaitForPreferences,
        SettingsPreferencesMessage.PreferencesDebounceElapsed(),
      )
      .expectExact(SavePreferences)
      .resolve(
        SavePreferences,
        SettingsPreferencesMessage.SucceededSavePreferences({
          profession: "developer",
          responseStyle: "Very brief",
          timezone: "UTC",
        }),
      );
  }),
);

it.effect(
  "the approval mode loads from its query, saves, and rolls back on failure",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(SettingsPreferencesPageNoDeps, {});
      story.loaded("preferences", user).loaded("hil", hil);
      assert.strictEqual(story.model.hilMode, "always_allow");

      story.send(
        SettingsPreferencesMessage.ChangedHilMode({ mode: "always_ask" }),
      );
      story.expectExact(SaveHilMode);
      assert.strictEqual(story.model.hilMode, "always_ask");
      assert.deepStrictEqual(story.pending[0]?.command.args, {
        mode: "always_ask",
      });

      story.resolve(
        SaveHilMode,
        SettingsPreferencesMessage.SucceededSaveHilMode(),
      );
      assert.strictEqual(story.model.hilMode, "always_ask");

      // React leaves the cache untouched on a failed mutation.
      story
        .send(SettingsPreferencesMessage.ChangedHilMode({ mode: "auto" }))
        .resolve(
          SaveHilMode,
          SettingsPreferencesMessage.FailedSaveHilMode({ message: "boom" }),
        );
      assert.strictEqual(story.model.hilMode, "always_ask");
    }),
);

it.effect("the approval mode select waits for its first query answer", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsPreferencesPageNoDeps, {});
    // No `hil` result: React's `isLoading` disables the select.
    scene.given(loadedModel, { preferences: user });
    scene.keepPending("hil");

    scene
      .expect(HtmlLocator.role("combobox", { name: "Approval mode" }))
      .toBeDisabled();

    scene.loaded("hil", { mode: "auto" });
    const select = HtmlLocator.role("combobox", { name: "Approval mode" });
    scene.expect(select).toBeDisabled(false);
    scene.expect(select).toHaveValue("auto");
    scene
      .expect(Locator.text("Run what you asked for; ask when it's unclear."))
      .toExist();
  }),
);

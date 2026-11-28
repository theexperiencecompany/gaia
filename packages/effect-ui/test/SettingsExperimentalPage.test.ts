import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  type FeatureFlagList,
  SaveFeatureFlag,
  SettingsExperimentalMessage,
  SettingsExperimentalPageNoDeps,
} from "../src/pages/settings/SettingsExperimentalPage";
import { ApiError } from "../src/services/Api";

const flags: FeatureFlagList = {
  features: [
    {
      available: true,
      description: "Run two agents at once.",
      enabled: false,
      key: "parallel",
      label: "Parallel agents",
      stage: "experimental",
      unavailable_reason: null,
    },
    {
      available: false,
      description: "Route every reply through the long model.",
      enabled: true,
      key: "long_model",
      label: "Long model",
      stage: "experimental",
      unavailable_reason: "Disabled on this instance",
    },
  ],
};

const toggled: FeatureFlagList = {
  features: flags.features.map((feature) =>
    feature.key === "parallel" ? { ...feature, enabled: true } : feature,
  ),
};

it.effect("the loaded flags render their rows, chips and switches", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsExperimentalPageNoDeps, {});
    scene.given({ overrides: {} }, { features: flags });

    scene.expect(Locator.text("Experimental features")).toExist();
    scene.expect(Locator.text("Parallel agents")).toExist();
    scene.expect(Locator.text("Run two agents at once.")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-warning/20 text-warning-700 dark:text-warning",
        ),
      )
      .toHaveCount(2);

    const parallel = HtmlLocator.role("switch", {
      name: "Turn Parallel agents on",
    });
    scene.expect(parallel).toBeChecked(false);
    scene.expect(parallel).toBeDisabled(false);

    // The killed flag is locked and carries its reason beside the row.
    const locked = HtmlLocator.role("switch", { name: "Turn Long model off" });
    scene.expect(locked).toBeChecked(true);
    scene.expect(locked).toBeDisabled();
    scene.expect(Locator.text("Disabled on this instance")).toExist();
  }),
);

it.effect("an empty list paints the nothing-to-try row", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsExperimentalPageNoDeps, {});
    scene.given({ overrides: {} }, { features: { features: [] } });

    scene.expect(Locator.text("Nothing to try right now")).toExist();
    scene.expect(Locator.text("New experiments will show up here.")).toExist();
  }),
);

it.effect("the first paint is the skeleton row, not the empty row", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsExperimentalPageNoDeps, {});
    scene.given({ overrides: {} }, {}).keepPending("features");

    // Two text skeletons and the switch skeleton.
    scene.expect(Locator.attr("data-loaded", "false")).toHaveCount(3);
    scene.expect(Locator.text("Nothing to try right now")).toBeAbsent();
  }),
);

it.effect("flipping a flag runs the PATCH and reflects it optimistically", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsExperimentalPageNoDeps, {});
    scene.given({ overrides: {} }, { features: flags });

    scene
      .click(HtmlLocator.role("switch", { name: "Turn Parallel agents on" }))
      .expectExact(SaveFeatureFlag);

    assert.deepStrictEqual(scene.pending[0]?.command.args, {
      key: "parallel",
      enabled: true,
    });

    // The optimistic patch is live while the PATCH runs, and every switch is
    // disabled for that window, as React's single mutation does.
    const parallel = HtmlLocator.role("switch", {
      name: "Turn Parallel agents off",
    });
    scene.expect(parallel).toBeChecked(true);
    scene
      .expect(HtmlLocator.role("switch", { name: "Turn Parallel agents off" }))
      .toBeDisabled();
    scene
      .expect(HtmlLocator.role("switch", { name: "Turn Long model off" }))
      .toBeDisabled();

    scene
      .resolve(
        SaveFeatureFlag,
        SettingsExperimentalMessage.SavedFlag({ key: "parallel" }),
      )
      .loaded("features", toggled);

    scene
      .expect(HtmlLocator.role("switch", { name: "Turn Parallel agents off" }))
      .toBeChecked(true);
    scene
      .expect(HtmlLocator.role("switch", { name: "Turn Parallel agents off" }))
      .toBeDisabled(false);
  }),
);

it.effect("a failed PATCH returns the flag to the server value", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SettingsExperimentalPageNoDeps, {});
    story.loaded("features", flags);

    story
      .send(
        SettingsExperimentalMessage.ChangedFlag({
          key: "parallel",
          enabled: true,
        }),
      )
      .expectExact(SaveFeatureFlag)
      .resolve(
        SaveFeatureFlag,
        SettingsExperimentalMessage.FailedFlag({
          key: "parallel",
          message: "boom",
        }),
      )
      .loaded("features", flags);

    assert.deepStrictEqual(story.model, { overrides: {} });
  }),
);

it.effect("a failed flags query leaves the card empty, as React does", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsExperimentalPageNoDeps, {});
    scene
      .given({ overrides: {} }, {})
      .loadFailed("features", new ApiError({ status: 500, message: "boom" }));

    scene.expect(Locator.text("Experimental features")).toExist();
    scene.expect(Locator.text("Nothing to try right now")).toBeAbsent();
    scene.expect(Locator.attr("data-loaded", "false")).toBeAbsent();
  }),
);

import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  PlayVoice,
  SelectVoice,
  SettingsVoiceMessage,
  SettingsVoicePageNoDeps,
  StarVoice,
  type VoiceList,
} from "../src/pages/settings/SettingsVoicePage";
import { ApiError } from "../src/services/Api";

const voices: VoiceList = {
  selected_voice_id: "v1",
  voices: [
    {
      accent: "American",
      country_code: "us",
      description: "Warm and clear",
      gender: "Female",
      language: "English",
      languages: ["English", "Spanish"],
      name: "Aurora",
      preview_url: "https://cdn.test/aurora.mp3",
      starred: true,
      voice_id: "v1",
    },
    {
      accent: "British",
      country_code: "gb",
      description: "Deep and calm",
      gender: "Male",
      language: "English",
      languages: ["English"],
      name: "Atlas",
      preview_url: null,
      starred: false,
      voice_id: "v2",
    },
  ],
};

const initialModel = {
  search: "",
  genderFilter: "all",
  countryFilter: "all",
  playingVoiceId: null,
  selectedOverride: null,
  starOverrides: {},
};

const selectedAtlas: VoiceList = {
  ...voices,
  selected_voice_id: "v2",
};

const starredAtlas: VoiceList = {
  ...voices,
  voices: voices.voices.map((voice) =>
    voice.voice_id === "v2" ? { ...voice, starred: true } : voice,
  ),
};

it.effect("the loaded voices render the filter bar and five columns", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsVoicePageNoDeps, {});
    scene.given(initialModel, { voices });

    // The page title and the Voice column both read "Voice".
    scene.expect(Locator.text("Voice", { exact: true })).toHaveCount(2);
    for (const column of ["Gender", "Language", "Country", "Preview"]) {
      scene.expect(Locator.text(column, { exact: true })).toExist();
    }

    scene.expect(Locator.text("Aurora")).toExist();
    scene.expect(Locator.text("Warm and clear")).toExist();
    scene.expect(Locator.text("Atlas")).toExist();
    // Each gender/accent is also an option in its native filter select.
    scene.expect(Locator.text("Female", { exact: true })).toHaveCount(2);
    scene.expect(Locator.text("Male", { exact: true })).toHaveCount(2);
    scene.expect(Locator.text("+1", { exact: true })).toExist();
    scene.expect(Locator.text("American", { exact: true })).toHaveCount(2);
    scene.expect(Locator.text("British", { exact: true })).toHaveCount(2);

    scene
      .expect(HtmlLocator.role("button", { name: "Unstar Aurora" }))
      .toExist();
    scene.expect(HtmlLocator.role("button", { name: "Star Atlas" })).toExist();

    // The selected row carries `aria-selected`; the other does not.
    scene.expect(Locator.attr("aria-selected", "true")).toHaveCount(1);
    scene
      .expect(
        Locator.inside(
          Locator.attr("aria-selected", "true"),
          Locator.text("Aurora"),
        ),
      )
      .toExist();

    scene
      .expect(HtmlLocator.role("button", { name: "Play Aurora preview" }))
      .toBeDisabled(false);
    scene
      .expect(HtmlLocator.role("button", { name: "Play Atlas preview" }))
      .toBeDisabled();
  }),
);

it.effect("the gender and country filters narrow the rows", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsVoicePageNoDeps, {});
    scene.given(initialModel, { voices });

    scene.change(
      HtmlLocator.role("combobox", { name: "Filter by gender" }),
      "Male",
    );

    scene.expect(Locator.text("Atlas")).toExist();
    scene.expect(Locator.text("Aurora")).toBeAbsent();

    scene.change(
      HtmlLocator.role("combobox", { name: "Filter by country" }),
      "British",
    );

    scene.expect(Locator.text("Atlas")).toExist();
    scene.expect(Locator.text("Aurora")).toBeAbsent();
  }),
);

it.effect("the search box matches names and descriptions", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsVoicePageNoDeps, {});
    scene.given(initialModel, { voices });

    scene.type(HtmlLocator.role("textbox", { name: "Search voices" }), "deep");

    scene.expect(Locator.text("Atlas")).toExist();
    scene.expect(Locator.text("Aurora")).toBeAbsent();
  }),
);

it.effect("selecting a voice without a sample issues only the PUT", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SettingsVoicePageNoDeps, {});
    story.loaded("voices", { ...voices, selected_voice_id: "v1" });

    story.send(SettingsVoiceMessage.PressedRow({ voiceId: "v2" }));
    story.expectExact(SelectVoice);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      voiceId: "v2",
    });
    // The choice paints before the PUT answers.
    assert.strictEqual(story.model.selectedOverride, "v2");

    story
      .resolve(
        SelectVoice,
        SettingsVoiceMessage.SelectedVoice({ voiceId: "v2" }),
      )
      .loaded("voices", selectedAtlas);

    assert.strictEqual(story.model.selectedOverride, "v2");
  }),
);

it.effect("selecting a voice with a sample also plays it", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SettingsVoicePageNoDeps, {});
    story.loaded("voices", { ...voices, selected_voice_id: "v2" });

    story.send(SettingsVoiceMessage.PressedRow({ voiceId: "v1" }));
    story.expectExact(SelectVoice, PlayVoice);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      voiceId: "v1",
    });
    assert.deepStrictEqual(story.pending[1]?.command.args, {
      voiceId: "v1",
      url: "https://cdn.test/aurora.mp3",
    });
    assert.strictEqual(story.model.playingVoiceId, "v1");
    assert.strictEqual(story.model.selectedOverride, "v1");

    story
      .resolve(PlayVoice, SettingsVoiceMessage.PreviewEnded({ voiceId: "v1" }))
      .resolve(
        SelectVoice,
        SettingsVoiceMessage.SelectedVoice({ voiceId: "v1" }),
      )
      .loaded("voices", voices);

    assert.isNull(story.model.playingVoiceId);
    // The server now holds the same selection; the override stays until a
    // later change reloads the list.
    assert.strictEqual(story.model.selectedOverride, "v1");
  }),
);

it.effect("starring a row issues the PUT", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsVoicePageNoDeps, {});
    scene.given(initialModel, { voices });

    scene
      .click(HtmlLocator.role("button", { name: "Star Atlas" }))
      .expectExact(StarVoice);

    assert.deepStrictEqual(scene.pending[0]?.command.args, {
      voiceId: "v2",
      starred: true,
    });

    scene
      .resolve(
        StarVoice,
        SettingsVoiceMessage.SavedStar({ voiceId: "v2", starred: true }),
      )
      .loaded("voices", starredAtlas);

    scene
      .expect(HtmlLocator.role("button", { name: "Unstar Atlas" }))
      .toExist();
  }),
);

it.effect(
  "the preview button plays, then flips back when the sample ends",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(SettingsVoicePageNoDeps, {});
      scene.given(initialModel, { voices });

      scene
        .click(HtmlLocator.role("button", { name: "Play Aurora preview" }))
        .expectExact(PlayVoice);

      assert.deepStrictEqual(scene.pending[0]?.command.args, {
        voiceId: "v1",
        url: "https://cdn.test/aurora.mp3",
      });

      scene
        .expect(HtmlLocator.role("button", { name: "Pause Aurora preview" }))
        .toExist();

      scene.resolve(
        PlayVoice,
        SettingsVoiceMessage.PreviewEnded({ voiceId: "v1" }),
      );
      scene
        .expect(HtmlLocator.role("button", { name: "Play Aurora preview" }))
        .toExist();
    }),
);

it.effect("the first paint is the loading row inside the table", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsVoicePageNoDeps, {});
    scene.given(initialModel, {}).keepPending("voices");

    scene.expect(Locator.text("Loading voices")).toExist();
    scene.expect(Locator.attr("data-loading", "true")).toHaveCount(1);
    scene.expect(Locator.text("No voices match your filters")).toBeAbsent();
  }),
);

it.effect("a failed catalog paints the empty-table message", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsVoicePageNoDeps, {});
    scene
      .given(initialModel, {})
      .loadFailed("voices", new ApiError({ status: 500, message: "boom" }));

    scene.expect(Locator.text("No voices match your filters")).toExist();
    scene.expect(Locator.text("Loading voices")).toBeAbsent();
  }),
);

it.effect("the star patch is live while the PUT runs", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SettingsVoicePageNoDeps, {});
    story.loaded("voices", voices);

    story
      .send(SettingsVoiceMessage.ToggledStar({ voiceId: "v2", starred: true }))
      .expectExact(StarVoice);

    // The query keeps the optimistic value until the run settles.
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      voiceId: "v2",
      starred: true,
    });

    story.resolve(
      StarVoice,
      SettingsVoiceMessage.SavedStar({ voiceId: "v2", starred: true }),
    );
  }),
);

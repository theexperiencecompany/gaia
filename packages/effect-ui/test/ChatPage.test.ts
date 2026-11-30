import { Query } from "@effect/ui";
import { HtmlCommand } from "@effect/ui/html";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect, Layer } from "effect";
import {
  ChatMessage,
  type ChatModel,
  ChatPageNoDeps,
  FocusComposer,
  GetChatUser,
  SubmitPrompt,
} from "../src/pages/chat/ChatPage";
import { timeBasedGreeting } from "../src/pages/chat/greeting";
import {
  MeasureIntegrationIcons,
  visibleIconCount,
} from "../src/pages/chat/integrations";
import { pickStarterPrompts } from "../src/pages/chat/starterPrompts";
import { Api, type ApiError } from "../src/services/Api";

const PLACEHOLDER = "What can I do for you today? (Type '/' for tools)";

const EMPTY_INTEGRATIONS = { integrations: [] };

const model: ChatModel = {
  name: "Ada",
  profession: "engineering",
  greeting: "What's brewing today, Ada?",
  suggestions: [
    { prompt: "Help me plan my day", icon: "TaskAdd" },
    { prompt: "What can you actually do for me?", icon: "Sparkles" },
  ],
  integrations: [],
  visibleIcons: 0,
  input: "",
};

const user = {
  name: "Ada",
  onboarding: { preferences: { profession: "engineering" } },
};

it.effect("GetChatUser requests /user/me and reads name and profession", () =>
  Effect.gen(function* () {
    const paths: string[] = [];
    const FakeApi = Layer.succeed(
      Api,
      Api.of({
        request: <A>(path: string): Effect.Effect<A, ApiError> =>
          Effect.sync(() => {
            paths.push(path);
            return {
              name: "Ada",
              onboarding: { preferences: { profession: "engineering" } },
            } as A;
          }),
      }),
    );

    const GetChatUserWithFakeApi = GetChatUser.layer.pipe(
      Layer.provide(FakeApi),
    );

    const fetched = yield* Effect.gen(function* () {
      const getUser = yield* GetChatUser;
      return yield* getUser({});
    }).pipe(Effect.provide(GetChatUserWithFakeApi));

    assert.deepStrictEqual(paths, ["/user/me"]);
    assert.strictEqual(fetched.name, "Ada");
    assert.strictEqual(
      fetched.onboarding?.preferences.profession,
      "engineering",
    );
  }).pipe(Effect.provide(Query.layer())),
);

it("the greeting matches the shared util for a pinned hour and random", () => {
  assert.strictEqual(
    timeBasedGreeting("Ada Lovelace", 9, () => 0),
    "What's brewing today, Ada?",
  );
  assert.strictEqual(
    timeBasedGreeting(undefined, 9, () => 0),
    "What's brewing today?",
  );
  assert.strictEqual(
    timeBasedGreeting("Ada Lovelace", 13, () => 0),
    "Afternoon check-in, Ada. What's next?",
  );
  // random() === 1 must not read past the template list.
  assert.strictEqual(
    timeBasedGreeting("Ada", 9, () => 1),
    "Let's build something cool, Ada",
  );
});

it("the starter prompts keep the React pool's contract", () => {
  const picked = pickStarterPrompts("engineering", () => 0.42);
  assert.strictEqual(picked.length, 3);
  assert.strictEqual(new Set(picked.map((p) => p.prompt)).size, 3);
  assert.isTrue(picked.some((p) => p.zeroSetup));
  assert.isTrue(
    picked.some((p) => p.archetypes?.includes("builder")),
    "an engineering account gets one builder prompt",
  );
});

it.effect(
  "the empty landing renders the greeting, composer and suggestions",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(ChatPageNoDeps, {});
      scene.given(model, { user, integrations: EMPTY_INTEGRATIONS });
      scene.expectMount(FocusComposer());

      scene.expect(Locator.text("What's brewing today, Ada?")).toExist();
      scene.expect(HtmlLocator.placeholder(PLACEHOLDER)).toExist();
      scene.expect(HtmlLocator.placeholder(PLACEHOLDER)).toHaveValue("");
      scene.expect(Locator.text("Help me plan my day")).toExist();
      scene.expect(Locator.text("Explore Use Cases")).toExist();
      scene.expect(HtmlLocator.role("img", { name: "GAIA Logo" })).toExist();
    }),
);

it("the icon strip reserves room for the overflow badge", () => {
  assert.strictEqual(visibleIconCount(648, 36), 36, "every icon fits");
  assert.strictEqual(
    visibleIconCount(600, 36),
    31,
    "the badge costs two icons",
  );
  assert.strictEqual(
    visibleIconCount(243, 36),
    11,
    "11 icons and a +25 badge fit in the measured strip",
  );
  assert.strictEqual(
    visibleIconCount(48, 36),
    1,
    "one icon plus the badge is the floor",
  );
  assert.strictEqual(visibleIconCount(20, 36), 0, "no lonely badge");
});

it.effect(
  "the integrations pill renders icons, the overflow count and the chevron",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(ChatPageNoDeps, {});
      scene.given(
        {
          ...model,
          integrations: [
            { id: "gmail", name: "Gmail" },
            { id: "slack", name: "Slack" },
            { id: "notion", name: "Notion" },
          ],
          visibleIcons: 2,
        },
        { user, integrations: EMPTY_INTEGRATIONS },
      );
      scene.expectMount(FocusComposer());
      scene.expectMount(MeasureIntegrationIcons({ total: 3 }));

      scene.expect(Locator.text("Connect your tools to GAIA")).toExist();
      scene.expect(Locator.attr("src", "/images/icons/gmail.webp")).toExist();
      scene.expect(Locator.attr("src", "/images/icons/slack.svg")).toExist();
      scene
        .expect(Locator.attr("src", "/images/icons/notion.webp"))
        .toHaveCount(0);
      scene.expect(Locator.text("+1")).toExist();
    }),
);

it.effect("a suggestion appends to the draft", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ChatPageNoDeps, {});
    scene.given(model, { user, integrations: EMPTY_INTEGRATIONS });
    scene.expectMount(FocusComposer());

    scene.type(HtmlLocator.placeholder(PLACEHOLDER), "Draft");
    scene.click(HtmlLocator.role("button", { name: "Help me plan my day" }));
    scene.expectExact(HtmlCommand.Focus);
    scene.resolve(HtmlCommand.Focus, { found: true });

    scene
      .expect(HtmlLocator.placeholder(PLACEHOLDER))
      .toHaveValue("Draft Help me plan my day");
  }),
);

it.effect("submitting the composer issues SubmitPrompt with the draft", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ChatPageNoDeps, {});
    scene.given(model, { user, integrations: EMPTY_INTEGRATIONS });
    scene.expectMount(FocusComposer());

    scene.type(HtmlLocator.placeholder(PLACEHOLDER), "Plan my day");
    scene.click(HtmlLocator.role("button", { name: "Send message" }));
    scene.expectExact(SubmitPrompt.make({ text: "Plan my day" }));
    scene.resolve(
      SubmitPrompt,
      ChatMessage.SubmittedPrompt({ text: "Plan my day" }),
    );
  }),
);

it.effect("Enter submits, Shift+Enter does not", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ChatPageNoDeps, {});
    scene.given(model, { user, integrations: EMPTY_INTEGRATIONS });
    scene.expectMount(FocusComposer());

    scene.type(HtmlLocator.placeholder(PLACEHOLDER), "Plan my day");
    scene.keydown(HtmlLocator.placeholder(PLACEHOLDER), "Enter");
    scene.expectExact(SubmitPrompt.make({ text: "Plan my day" }));
    scene.resolve(
      SubmitPrompt,
      ChatMessage.SubmittedPrompt({ text: "Plan my day" }),
    );

    scene.keydown(HtmlLocator.placeholder(PLACEHOLDER), "Enter", {
      shift: true,
    });
    scene.expectIgnored();
  }),
);

it.effect("an empty draft never submits", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(ChatPageNoDeps, {});
    story.given(model, { user, integrations: EMPTY_INTEGRATIONS });

    story.send(ChatMessage.PressedSubmit());

    assert.strictEqual(story.model.input, "");
  }),
);

it.effect("a typed draft submits through SubmitPrompt", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(ChatPageNoDeps, {});
    story.given(model, { user, integrations: EMPTY_INTEGRATIONS });

    story.send(ChatMessage.UpdatedInput({ text: "Plan my day" }));
    story.send(ChatMessage.PressedSubmit());
    story.expectExact(SubmitPrompt.make({ text: "Plan my day" }));
    story.resolve(
      SubmitPrompt,
      ChatMessage.SubmittedPrompt({ text: "Plan my day" }),
    );

    assert.strictEqual(story.model.input, "Plan my day");
  }),
);

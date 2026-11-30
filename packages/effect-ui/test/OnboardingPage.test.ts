import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import { AsyncResult } from "effect/reactivity";
import {
  AnimateIntroScene,
  browserTimezone,
  canSubmitNeeds,
  FocusOwnWords,
  HandOffToReactOnboarding,
  initialOnboardingModel,
  isAtNeedsCap,
  MeasureComposer,
  OnboardingMessage,
  OnboardingPageNoDeps,
  preferencesBody,
  progressOf,
  QUESTIONS,
  SaveOnboardingPreferences,
  SubmitOnboarding,
  stageOf,
  submitBody,
  WaitIntroExit,
  WaitSceneOne,
  WaitSceneThree,
  WaitSceneTwo,
} from "../src/pages/onboarding/OnboardingPage";

const user = {
  user_id: "user-1",
  name: "Dev User",
  email: "dev@gaia.local",
  onboarding: {
    completed: false,
    preferences: { profession: null, needs: null, other_need: null },
    getting_started_conversation_id: null,
  },
};

const pro = { is_subscribed: true, plan_type: "pro" as const };
const free = { is_subscribed: false, plan_type: null };

/** The Model after `/user/me` answers for a returning user. */
const loadedModel = (
  overrides: Partial<typeof initialOnboardingModel> = {},
) => ({
  ...initialOnboardingModel,
  userId: user.user_id,
  name: user.name,
  email: user.email,
  hydratedFor: user.user_id,
  introSeen: true,
  ...overrides,
});

it("the stage cursor matches the React wizard's order", () => {
  const base = loadedModel();
  assert.strictEqual(stageOf(base, AsyncResult.success(free)), "questions");

  const answered = loadedModel({ questionIndex: QUESTIONS.length });
  assert.strictEqual(stageOf(answered, AsyncResult.success(free)), "payment");
  assert.strictEqual(stageOf(answered, AsyncResult.success(pro)), "paidReveal");
  assert.strictEqual(
    stageOf(
      loadedModel({ questionIndex: 2, paidRevealAcked: true }),
      AsyncResult.success(pro),
    ),
    "platformPick",
  );
  assert.strictEqual(
    stageOf(
      loadedModel({
        questionIndex: 2,
        paidRevealAcked: true,
        platformsConfirmed: true,
      }),
      AsyncResult.success(pro),
    ),
    "chat",
  );
});

it("progress fills the answered steps, then each stage", () => {
  assert.strictEqual(
    progressOf(loadedModel({ questionIndex: 1 }), "questions"),
    1,
  );
  assert.strictEqual(progressOf(loadedModel(), "payment"), 2);
  assert.strictEqual(progressOf(loadedModel(), "platformPick"), 4);
  assert.strictEqual(progressOf(loadedModel(), "chat"), 5);
});

it("the needs gates are the reducer's", () => {
  assert.isFalse(canSubmitNeeds(loadedModel()));
  assert.isTrue(
    canSubmitNeeds(loadedModel({ selectedNeeds: ["inbox"], questionIndex: 2 })),
  );
  assert.isTrue(
    canSubmitNeeds(
      loadedModel({ otherNeed: "Book my travel", questionIndex: 2 }),
    ),
  );
  assert.isFalse(
    isAtNeedsCap(loadedModel({ selectedNeeds: ["inbox", "calendar"] })),
  );
  assert.isTrue(
    isAtNeedsCap(
      loadedModel({
        selectedNeeds: ["inbox", "calendar"],
        otherNeedOpen: true,
      }),
    ),
  );
});

it.effect("the welcome scene draws GAIA's intro words", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(OnboardingPageNoDeps, {});
    scene.given(loadedModel({ introSeen: false }), {
      user,
      subscription: free,
    });
    scene.expectMount(AnimateIntroScene({ kind: "char" }));

    scene.expect(Locator.text("Welcome")).toExist();
    scene.expect(Locator.text("GAIA")).toExist();
  }),
);

it.effect(
  "Q1 renders the transcript, the profession chips and a disabled Continue",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(OnboardingPageNoDeps, {});
      scene.given(loadedModel(), { user, subscription: free });

      scene
        .expect(Locator.text("Hey Dev! I\u2019m GAIA. Nice to meet you."))
        .toExist();
      scene.expect(Locator.text("So, what do you do for work?")).toExist();
      scene.expect(Locator.text("Founder / CEO")).toExist();
      scene
        .expect(HtmlLocator.role("group", { name: "What do you do for work?" }))
        .toExist();
      scene
        .expect(HtmlLocator.role("button", { name: "Continue" }))
        .toBeDisabled();
      scene
        .expect(HtmlLocator.role("button", { name: "Founder / CEO" }))
        .toHaveAttribute("aria-pressed", "false");
      // HeroUI pads a chipped label 4px further left when the chip carries a
      // start icon; without it every chip is 4px narrower and the right-aligned
      // rows shift left of React's.
      scene
        .expect(Locator.text("Founder / CEO"))
        .toHaveAttribute("class", "flex-1 text-inherit px-2 pl-1 font-medium");
    }),
);

it.effect("Q2 offers the role's needs first and the picks hint", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(OnboardingPageNoDeps, {});
    scene.given(
      loadedModel({
        questionIndex: 1,
        responses: { profession: "founder" },
      }),
      { user, subscription: free },
    );

    scene.expect(Locator.text("Founder, got it.")).toExist();
    scene.expect(Locator.text("Team updates I chase")).toExist();
    scene.expect(Locator.text("Inbox out of control")).toExist();
    scene.expect(Locator.text("3 left")).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Continue" }))
      .toBeDisabled();
  }),
);

it.effect("a picked need enables Continue and spends a pick", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(OnboardingPageNoDeps, {});
    scene.given(
      loadedModel({
        questionIndex: 1,
        responses: { profession: "founder" },
        selectedNeeds: ["inbox", "founder_team_updates", "calendar"],
      }),
      { user, subscription: free },
    );

    scene
      .expect(Locator.text("Don't worry, you can hand me more later."))
      .toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Continue" }))
      .toBeDisabled(false);
    scene
      .expect(HtmlLocator.role("button", { name: "Inbox out of control" }))
      .toHaveAttribute("aria-pressed", "true");
    // At the cap, an unselected chip is dimmed, not pickable.
    scene
      .expect(HtmlLocator.role("button", { name: "Something else" }))
      .toHaveAttribute("class", /pointer-events-none/);
  }),
);

it.effect("Other opens the free-text field, and Enter takes the answer", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(OnboardingPageNoDeps, {});
    scene.given(loadedModel({ draftProfession: "other" }), {
      user,
      subscription: free,
    });
    scene.expectMount(FocusOwnWords());

    const input = HtmlLocator.placeholder("What do you do?");
    scene.expect(input).toHaveValue("");
    scene
      .expect(HtmlLocator.role("button", { name: "Continue" }))
      .toBeDisabled(false);

    scene.type(input, "Pilot");
    scene.expect(input).toHaveValue("Pilot");
    scene
      .expect(HtmlLocator.role("button", { name: "Continue" }))
      .toBeDisabled(false);

    // Enter commits the answer and moves the page to Q2.
    scene.keydown(input, "Enter");
    scene
      .expect(
        Locator.text(
          "What do you want off your plate first? Pick up to three.",
        ),
      )
      .toExist();
  }),
);

it.effect("the profession and needs answers save once, then skip submits", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(OnboardingPageNoDeps, {});
    story.given(loadedModel({ paidRevealAcked: true }), {
      user,
      subscription: pro,
    });

    story.send(OnboardingMessage.SelectedProfession({ value: "founder" }));
    assert.strictEqual(story.model.draftProfession, "founder");
    story.send(OnboardingMessage.SubmittedProfession());
    assert.strictEqual(story.model.questionIndex, 1);

    story.send(OnboardingMessage.ToggledNeed({ value: "inbox" }));
    story.send(OnboardingMessage.ToggledNeed({ value: "calendar" }));
    assert.deepStrictEqual(story.model.selectedNeeds, ["inbox", "calendar"]);

    story.send(OnboardingMessage.SubmittedNeeds());
    story.expectExact(SaveOnboardingPreferences);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      profession: "founder",
      needs: ["inbox", "calendar"],
      otherNeed: "",
    });

    story.resolve(
      SaveOnboardingPreferences,
      OnboardingMessage.SucceededSavePreferences(),
    );
    assert.isTrue(story.model.preferencesPersisted);

    story.send(OnboardingMessage.SkippedPlatforms());
    story.expectExact(SubmitOnboarding);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      profession: "founder",
      needs: ["inbox", "calendar"],
      otherNeed: "",
      timezone: browserTimezone(),
    });

    story.resolve(
      SubmitOnboarding,
      OnboardingMessage.SucceededSubmitOnboarding({
        conversationId: null,
      }),
    );
    assert.isTrue(story.model.submitted);
    assert.isFalse(story.model.submitting);
  }),
);

it("the save and submit bodies match React's JSON", () => {
  assert.deepStrictEqual(
    JSON.parse(
      preferencesBody({
        profession: "founder",
        needs: ["inbox", "calendar"],
        otherNeed: "",
      }),
    ),
    { profession: "founder", needs: ["inbox", "calendar"] },
  );
  assert.deepStrictEqual(
    JSON.parse(
      preferencesBody({
        profession: "founder",
        needs: ["inbox"],
        otherNeed: "Book my travel",
      }),
    ),
    {
      profession: "founder",
      needs: ["inbox"],
      other_need: "Book my travel",
    },
  );
  assert.deepStrictEqual(
    JSON.parse(
      submitBody({
        profession: "founder",
        needs: [],
        otherNeed: "Book my travel",
        timezone: "UTC",
      }),
    ),
    {
      profession: "founder",
      needs: [],
      other_need: "Book my travel",
      timezone: "UTC",
    },
  );
});

it.effect("a reached pricing stage hands back to the React route once", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(OnboardingPageNoDeps, {});
    story.given(loadedModel({ questionIndex: 2 }), {
      user,
      subscription: free,
    });

    story.send(OnboardingMessage.SubscriptionResolved());
    story.expectExact(HandOffToReactOnboarding);
    assert.isTrue(story.model.handedOff);

    story.resolve(
      HandOffToReactOnboarding,
      OnboardingMessage.HandedOffToReact(),
    );
  }),
);

it.effect("the platform pick draws the app buttons and Skip", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(OnboardingPageNoDeps, {});
    scene.given(loadedModel({ questionIndex: 2, paidRevealAcked: true }), {
      user,
      subscription: pro,
    });

    scene
      .expect(Locator.text("Last thing! Which app do you basically live in?"))
      .toExist();
    scene.expect(HtmlLocator.role("button", { name: /Telegram/ })).toExist();
    scene.expect(HtmlLocator.role("button", { name: /WhatsApp/ })).toExist();
    scene.expect(HtmlLocator.role("button", { name: /iMessage/ })).toExist();
    scene.expect(HtmlLocator.role("button", { name: "Skip" })).toExist();
    scene.expect(Locator.text("Slack")).toExist();
    scene.expect(Locator.text("Discord")).toExist();
  }),
);

it.effect(
  "the finish stage waits on the server, then offers Start chatting",
  () =>
    Effect.gen(function* () {
      const waiting = yield* HtmlScene.make(OnboardingPageNoDeps, {});
      waiting.given(
        loadedModel({
          questionIndex: 2,
          paidRevealAcked: true,
          platformsConfirmed: true,
          submitting: true,
        }),
        { user, subscription: pro },
      );
      waiting
        .expect(Locator.text("One sec, starting our first chat\u2026"))
        .toExist();
      waiting.expect(Locator.attr("aria-label", "Finishing setup")).toExist();
      waiting
        .expect(HtmlLocator.role("button", { name: "Start chatting" }))
        .toBeAbsent();

      const ready = yield* HtmlScene.make(OnboardingPageNoDeps, {});
      ready.given(
        loadedModel({
          questionIndex: 2,
          paidRevealAcked: true,
          platformsConfirmed: true,
        }),
        { user, subscription: pro },
      );
      ready.expectMount(MeasureComposer());
      ready
        .expect(HtmlLocator.role("button", { name: "Start chatting" }))
        .toExist();
      // Idle, not waiting: React draws no dots until the click submits.
      ready.expect(Locator.attr("aria-label", "Finishing setup")).toBeAbsent();
    }),
);

it.effect("a failed submit shows the retry copy and button", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(OnboardingPageNoDeps, {});
    scene.given(
      loadedModel({
        questionIndex: 2,
        paidRevealAcked: true,
        platformsConfirmed: true,
        submissionError: "boom",
      }),
      { user, subscription: pro },
    );
    scene.expectMount(MeasureComposer());

    scene
      .expect(
        Locator.text(
          "Hmm, I couldn\u2019t finish setting up our chat. Mind trying again?",
        ),
      )
      .toExist();
    scene.expect(HtmlLocator.role("button", { name: "Try again" })).toExist();
  }),
);

it.effect("a returning account resumes after Q2 from the server draft", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(OnboardingPageNoDeps, {});
    story.given(loadedModel({ introSeen: null, hydratedFor: "" }), {
      subscription: free,
    });

    story.loaded("user", {
      ...user,
      onboarding: {
        completed: false,
        preferences: {
          profession: "founder",
          needs: ["inbox", "a_need_the_api_dropped"],
          other_need: "Book my travel",
        },
        getting_started_conversation_id: null,
      },
    });

    assert.strictEqual(story.model.questionIndex, QUESTIONS.length);
    assert.isTrue(story.model.preferencesPersisted);
    assert.deepStrictEqual(story.model.selectedNeeds, ["inbox"]);
    assert.isTrue(story.model.otherNeedOpen);
    assert.strictEqual(story.model.otherNeed, "Book my travel");
    // A fresh browser still meets the intro before the resumed questions.
    assert.isFalse(story.model.introSeen);
    story
      .expectExact(WaitSceneOne)
      .resolve(
        WaitSceneOne,
        OnboardingMessage.AdvancedIntroScene({ scene: "2" }),
      )
      .expectExact(WaitSceneTwo)
      .resolve(
        WaitSceneTwo,
        OnboardingMessage.AdvancedIntroScene({ scene: "3" }),
      )
      .expectExact(WaitSceneThree)
      .resolve(WaitSceneThree, OnboardingMessage.HandedIntroOff())
      .expectExact(WaitIntroExit)
      .resolve(WaitIntroExit, OnboardingMessage.FinishedIntro());

    assert.isTrue(story.model.introSeen);
  }),
);

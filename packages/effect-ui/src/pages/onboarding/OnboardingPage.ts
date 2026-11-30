import { Component, Mount } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { AsyncResult } from "effect/reactivity";
import type { ApiError } from "../../services/Api";
import { ChatStage, Composer, devSkip } from "./onboardingChatStage";
import {
  DevSkipOnboarding,
  HandOffToReactOnboarding,
  MeasureComposer,
  SaveOnboardingPreferences,
  SubmitOnboarding,
  WaitIntroExit,
  WaitSceneOne,
  WaitSceneThree,
  WaitSceneTwo,
} from "./onboardingCommands";
import { browserTimezone, FIELD_NAMES, QUESTIONS } from "./onboardingCopy";
import { IntroOverlay } from "./onboardingIntro";
import {
  canSubmitNeeds,
  draftFromPreferences,
  initialOnboardingModel,
  isAtNeedsCap,
  OnboardingMessage,
  OnboardingModel,
  type OnboardingStage,
  remember,
  stageOf,
} from "./onboardingModel";
import { PlatformStage } from "./onboardingPlatformStage";
import { Progress } from "./onboardingProgress";
import {
  GetOnboardingUser,
  GetSubscriptionStatus,
  type SubscriptionStatus,
} from "./onboardingQueries";
import { QuestionsStage } from "./onboardingQuestionsStage";
import {
  clearPersistedState,
  loadIntroSeen,
  loadPersistedState,
  saveIntroSeen,
} from "./onboardingStorage";
import {
  BlurStack,
  BOTTOM_BLUR_LAYERS,
  TOP_BLUR_LAYERS,
} from "./onboardingStyles";

export type { Option, Question } from "./onboarding.types";
export {
  AnimateIntroScene,
  DevSkipOnboarding,
  HandOffToReactOnboarding,
  MeasureComposer,
  preferencesBody,
  SaveOnboardingPreferences,
  SubmitOnboarding,
  submitBody,
  WaitIntroExit,
  WaitSceneOne,
  WaitSceneThree,
  WaitSceneTwo,
} from "./onboardingCommands";
export { FocusOwnWords } from "./onboardingControls";
export {
  browserTimezone,
  FIELD_NAMES,
  FINISH_CTA_LABEL,
  FINISH_FAILED_MESSAGE,
  FINISH_RETRY_LABEL,
  FINISHING_MESSAGE,
  firstNameOf,
  isKnownNeed,
  isListedProfession,
  messageBreakToken,
  NEED_LABELS,
  NEED_OPTIONS,
  NEEDS_MAX_SELECTION,
  NEEDS_MIN_SELECTION,
  needOptionsFor,
  needsHint,
  OTHER_NEED,
  OTHER_NEED_MAX_LENGTH,
  OTHER_NEED_OPTION,
  OTHER_PROFESSION,
  PLATFORM_INTRO_LINES,
  PROFESSION_MAX_LENGTH,
  PROFESSION_OPTIONS,
  PROGRESS_TOTAL_STEPS,
  QUESTIONS,
  ROLE_NEED_OPTIONS,
} from "./onboardingCopy";
export {
  canSubmitNeeds,
  initialOnboardingModel,
  isAtNeedsCap,
  OnboardingMessage,
  OnboardingModel,
  OnboardingStage,
  progressOf,
  stageOf,
  transcriptOf,
} from "./onboardingModel";
export {
  GetOnboardingUser,
  GetSubscriptionStatus,
  OnboardingUser,
  SubmitOnboardingResponse,
  SubscriptionStatus,
} from "./onboardingQueries";
export {
  clearPersistedState,
  loadIntroSeen,
  loadPersistedState,
  saveIntroSeen,
  savePersistedState,
} from "./onboardingStorage";

/**
 * `/onboarding`, ported from
 * `apps/web/src/app/[locale]/(main)/onboarding/page.tsx` and
 * `apps/web/src/features/onboarding/**`: `OnboardingShell`, `OnboardingProgress`,
 * `OnboardingIntro`, `MessagesRegion`, `OnboardingMessages`,
 * `OnboardingBotBubble`, `OnboardingInput`, `DevSkipOnboarding`, and the
 * `questions`, `platformPick` and `chat` stages.
 *
 * Parity notes:
 *
 * - Every class comes from the React tree. The HeroUI chip, button and input
 *   class lists are the ones `@heroui/theme` resolves for the same props, and
 *   the iMessage bubbles reuse the app's global `imessage-*` CSS.
 * - The bot bubble is `ChatBubbleBot` with onboarding's inert defaults: one
 *   bubble per `NEW_MESSAGE_BREAK` part, the GAIA avatar pinned to its lane,
 *   and the disabled footer React also draws.
 * - Responsive branches React reads from `useIsMobile` are CSS breakpoints
 *   here (`max-md:`), so a settled mobile paint has the same DOM.
 * - The intro's character and word reveals run through the Web Animations API
 *   from a Mount; the page-level fade/blur transitions and the staged typing
 *   reveal are not ported, so bubbles and chips paint at their settled state.
 * - Not ported: the payment and receipt stages (they belong to the pricing
 *   feature), the restart confirmation modal, the phone-link modal, the
 *   platform preview demo, the toasts, and analytics. When the wizard reaches
 *   payment or the receipt, the page hands back to the React route with the
 *   wizard's progress already saved under the same localStorage keys.
 */

const hasComposer = (model: OnboardingModel, stage: OnboardingStage): boolean =>
  stage === "chat" && !model.submitting;

const OnboardingDef = Html.component({
  name: "OnboardingPage",
  model: OnboardingModel,
  message: OnboardingMessage,
  queries: {
    user: {
      query: GetOnboardingUser,
      args: () => ({}),
      onChange: (result) =>
        AsyncResult.match(result, {
          onInitial: () => OnboardingMessage.NothingChanged(),
          onFailure: () => OnboardingMessage.NothingChanged(),
          onSuccess: ({ value }) => {
            const preferences = value.onboarding?.preferences;
            return OnboardingMessage.SyncedUser({
              userId: value.user_id,
              name: value.name ?? "",
              email: value.email ?? "",
              completed: value.onboarding?.completed ?? false,
              profession: preferences?.profession ?? "",
              needs: preferences?.needs ?? [],
              otherNeed: preferences?.other_need ?? "",
            });
          },
        }),
    },
    subscription: {
      query: GetSubscriptionStatus,
      args: () => ({}),
      onChange: (result) =>
        AsyncResult.match(result, {
          onInitial: () => OnboardingMessage.NothingChanged(),
          onFailure: () => OnboardingMessage.NothingChanged(),
          onSuccess: () => OnboardingMessage.SubscriptionResolved(),
        }),
    },
  },
});

/** A stage the port does not own: hand it back to the React route once. */
const needsHandOff = (
  model: OnboardingModel,
  subscription: AsyncResult.AsyncResult<SubscriptionStatus, ApiError>,
): boolean => {
  if (model.handedOff) return false;
  // An unresolved status parks React on the payment spinner; wait for the
  // answer rather than handing a paying user back before it lands. A failed
  // read is resolved as far as this port is concerned: React owns its retry.
  if (
    AsyncResult.getOrElse(subscription, () => undefined) === undefined &&
    !AsyncResult.isFailure(subscription)
  ) {
    return false;
  }
  const stage = stageOf(model, subscription);
  return stage === "payment" || stage === "paidReveal";
};

export const OnboardingPageNoDeps = OnboardingDef.make({
  init: () => initialOnboardingModel,

  update: {
    SyncedUser: ($, message) => {
      if ($.model.hydratedFor === message.userId && message.userId !== "") {
        return $.evolve({
          name: message.name,
          email: message.email,
          completed: message.completed,
        });
      }

      let partial = loadPersistedState(message.userId);
      if (partial?.preferencesPersisted === true && message.profession === "") {
        clearPersistedState(message.userId);
        partial = null;
      }
      const serverDraft = draftFromPreferences({
        profession: message.profession,
        needs: message.needs,
        otherNeed: message.otherNeed,
      });
      const restored = partial ?? serverDraft;
      const introSeen = loadIntroSeen(message.userId);
      const next: OnboardingModel = {
        ...initialOnboardingModel,
        ...(restored ?? {}),
        userId: message.userId,
        name: message.name,
        email: message.email,
        completed: message.completed,
        hydratedFor: message.userId,
        introSeen,
      };

      const retrySave =
        next.questionIndex >= QUESTIONS.length &&
        !next.preferencesPersisted &&
        (next.responses[FIELD_NAMES.PROFESSION] ?? "") !== "" &&
        (next.selectedNeeds.length > 0 || next.otherNeed.trim() !== "");

      return $.combine(
        (step) => step.set(next),
        (step) =>
          next.introSeen === false ? step.run(WaitSceneOne.make()) : step.model,
        (step) =>
          retrySave
            ? step.run(
                SaveOnboardingPreferences.make({
                  profession: next.responses[FIELD_NAMES.PROFESSION] ?? "",
                  needs: next.selectedNeeds,
                  otherNeed: next.otherNeed.trim(),
                }),
              )
            : step.model,
      );
    },

    SubscriptionResolved: ($) =>
      needsHandOff($.model, $.queries.subscription)
        ? $.evolve({ handedOff: true }).run(HandOffToReactOnboarding.make())
        : $.model,
    NothingChanged: ($) => $.model,

    AdvancedIntroScene: ($, { scene }) =>
      $.evolve({ introScene: scene }).run(
        scene === "2" ? WaitSceneTwo.make() : WaitSceneThree.make(),
      ),
    HandedIntroOff: ($) => {
      saveIntroSeen($.model.userId);
      return $.evolve({ introSeen: true, introExiting: true }).run(
        WaitIntroExit.make(),
      );
    },
    FinishedIntro: ($) => $.evolve({ introExiting: false }),

    SelectedProfession: ($, { value }) => $.evolve({ draftProfession: value }),
    SubmittedProfession: ($) => {
      const draft = $.model.draftProfession;
      if (draft === null || draft === "") return $.model;
      const responses = {
        ...$.model.responses,
        [FIELD_NAMES.PROFESSION]: draft,
      };
      remember({ ...$.model, responses, questionIndex: 1 });
      return $.evolve({
        responses,
        questionIndex: 1,
        draftProfession: null,
      });
    },
    ToggledNeed: ($, { value }) => {
      if ($.model.selectedNeeds.includes(value)) {
        const next = {
          ...$.model,
          selectedNeeds: $.model.selectedNeeds.filter((need) => need !== value),
        };
        remember(next);
        return $.evolve({ selectedNeeds: next.selectedNeeds });
      }
      if (isAtNeedsCap($.model)) return $.model;
      const selectedNeeds = [...$.model.selectedNeeds, value];
      remember({ ...$.model, selectedNeeds });
      return $.evolve({ selectedNeeds });
    },
    ToggledOtherNeed: ($) => {
      if ($.model.otherNeedOpen) {
        remember({ ...$.model, otherNeedOpen: false, otherNeed: "" });
        return $.evolve({ otherNeedOpen: false, otherNeed: "" });
      }
      if (isAtNeedsCap($.model)) return $.model;
      remember({ ...$.model, otherNeedOpen: true });
      return $.evolve({ otherNeedOpen: true });
    },
    ChangedOtherNeed: ($, { value }) => {
      remember({ ...$.model, otherNeed: value });
      return $.evolve({ otherNeed: value });
    },
    SubmittedNeeds: ($) => {
      if (!canSubmitNeeds($.model)) return $.model;
      const profession = $.model.responses[FIELD_NAMES.PROFESSION] ?? "";
      const otherNeed = $.model.otherNeed.trim();
      remember({
        ...$.model,
        questionIndex: QUESTIONS.length,
        otherNeed,
      });
      const handOff = needsHandOff(
        { ...$.model, questionIndex: QUESTIONS.length, otherNeed },
        $.queries.subscription,
      );
      return $.evolve({
        questionIndex: QUESTIONS.length,
        otherNeed,
        ...(handOff ? { handedOff: true } : {}),
      }).run(
        SaveOnboardingPreferences.make({
          profession,
          needs: $.model.selectedNeeds,
          otherNeed,
        }),
        ...(handOff ? [HandOffToReactOnboarding.make()] : []),
      );
    },

    SucceededSavePreferences: ($) => {
      remember({ ...$.model, preferencesPersisted: true });
      return $.evolve({ preferencesPersisted: true });
    },
    FailedSavePreferences: ($) => $.model,

    ConnectedPlatform: ($, { platform }) => {
      const next = {
        ...$.model,
        connectedPlatform: platform,
        platformsConfirmed: true,
        submitting: !$.model.completed,
        submissionError: null,
      };
      remember(next);
      return $.evolve({
        connectedPlatform: platform,
        platformsConfirmed: true,
        submitting: next.submitting,
        submissionError: null,
      }).run(...($.model.completed ? [] : [submitCommand(next)]));
    },
    SkippedPlatforms: ($) => {
      const next = {
        ...$.model,
        platformsConfirmed: true,
        submitting: !$.model.completed,
        submissionError: null,
      };
      remember(next);
      return $.evolve({
        platformsConfirmed: true,
        submitting: next.submitting,
        submissionError: null,
      }).run(...($.model.completed ? [] : [submitCommand(next)]));
    },

    SubmittedOnboarding: ($) => {
      if (
        $.model.completed ||
        $.model.submitting ||
        ($.model.responses[FIELD_NAMES.PROFESSION] ?? "") === ""
      ) {
        return $.model;
      }
      return $.evolve({ submitting: true, submissionError: null }).run(
        submitCommand($.model),
      );
    },
    SucceededSubmitOnboarding: ($) =>
      $.evolve({ submitting: false, submitted: true }),
    FailedSubmitOnboarding: ($, { message }) =>
      $.evolve({ submitting: false, submissionError: message }),

    PressedDevSkip: ($) =>
      $.evolve({ devSkipping: true }).run(DevSkipOnboarding.make()),
    SucceededDevSkip: ($) => $.evolve({ devSkipping: false }),
    FailedDevSkip: ($) => $.evolve({ devSkipping: false }),

    HandedOffToReact: ($) => $.model,
    HandedOff: ($) => $.model,
    MeasuredComposer: ($, { height }) => $.evolve({ composerHeight: height }),
  },

  view: (h, model) => {
    const stage = stageOf(model, h.queries.subscription);
    const introResolved = model.introSeen !== null;
    const introDone = model.introSeen === true;
    const overlayVisible = introResolved && (!introDone || model.introExiting);
    const composer = Composer(h, model, stage);
    const isPricingStage = stage === "payment" || stage === "paidReveal";
    const paddingBottom =
      Math.max(hasComposer(model, stage) ? model.composerHeight : 0, 96) + 24;

    const content = isPricingStage
      ? null
      : stage === "questions"
        ? QuestionsStage(h, model)
        : stage === "platformPick"
          ? PlatformStage(h, model)
          : stage === "chat"
            ? ChatStage(h, model)
            : null;

    return h.div.class("contents").children(
      h.div
        .class(
          "fixed inset-0 z-50 flex flex-col bg-primary-bg backdrop-blur-2xl",
        )
        .children(
          h.div
            .attr("aria-hidden", "true")
            .attr(
              "style",
              "background-image:url('/images/wallpapers/bands_gradient_black.png')",
            )
            .class(
              "pointer-events-none absolute inset-0 z-0 bg-center bg-cover opacity-40",
            ),
          Progress(h, model, stage),
          h.div
            .class("relative z-10 flex-1 overflow-y-auto px-4 pt-20 sm:pt-36")
            .children(
              h.div
                .attr("style", `padding-bottom:${paddingBottom}px`)
                .class("relative mx-auto w-full max-w-3xl")
                .children(introDone ? content : null),
            ),
          BlurStack(
            h,
            "pointer-events-none fixed top-0 right-0 left-0 z-20 h-24",
            TOP_BLUR_LAYERS,
          ),
          BlurStack(
            h,
            "pointer-events-none fixed right-0 bottom-0 left-0 z-20 h-24",
            BOTTOM_BLUR_LAYERS,
          ),
          composer === null
            ? null
            : h.div
                .class(
                  "fixed inset-x-0 bottom-0 z-30 mx-auto w-full max-w-lg pb-3",
                )
                .onMount(
                  MeasureComposer().pipe(
                    Mount.map(({ height }: { readonly height: number }) =>
                      OnboardingMessage.MeasuredComposer({ height }),
                    ),
                  ),
                )
                .children(composer),
          devSkip(h, model),
        ),
      overlayVisible ? IntroOverlay(h, model) : null,
    );
  },
});

const submitCommand = (model: OnboardingModel) =>
  SubmitOnboarding.make({
    profession: model.responses[FIELD_NAMES.PROFESSION] ?? "",
    needs: model.selectedNeeds,
    otherNeed: model.otherNeed.trim(),
    timezone: browserTimezone(),
  });

export const OnboardingPage = OnboardingPageNoDeps.pipe(
  Component.provide([
    GetOnboardingUser.layer,
    GetSubscriptionStatus.layer,
    WaitSceneOne.layer,
    WaitSceneTwo.layer,
    WaitSceneThree.layer,
    WaitIntroExit.layer,
    SaveOnboardingPreferences.layer,
    SubmitOnboarding.layer,
    DevSkipOnboarding.layer,
    HandOffToReactOnboarding.layer,
  ]),
);

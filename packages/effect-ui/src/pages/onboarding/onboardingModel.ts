import { UiSchema } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import type { ApiError } from "../../services/Api";
import type { PersistedState, TranscriptMessage } from "./onboarding.types";
import {
  FIELD_NAMES,
  isKnownNeed,
  NEED_LABELS,
  NEEDS_MAX_SELECTION,
  NEEDS_MIN_SELECTION,
  PROFESSION_OPTIONS,
  QUESTIONS,
} from "./onboardingCopy";
import type { SubscriptionStatus } from "./onboardingQueries";
import { savePersistedState } from "./onboardingStorage";

export const OnboardingStage = Schema.Literals([
  "questions",
  "payment",
  "paidReveal",
  "platformPick",
  "chat",
]);

export type OnboardingStage = typeof OnboardingStage.Type;

export const OnboardingModel = Schema.Struct({
  userId: Schema.String,
  name: Schema.String,
  email: Schema.String,
  completed: Schema.Boolean,
  hydratedFor: Schema.String,
  /** `null` until storage has been read, exactly as React's `introSeen`. */
  introSeen: Schema.NullOr(Schema.Boolean),
  introScene: Schema.Literals(["1", "2", "3"]),
  introExiting: Schema.Boolean,
  responses: Schema.Record(Schema.String, Schema.String),
  questionIndex: Schema.Number,
  draftProfession: Schema.NullOr(Schema.String),
  selectedNeeds: Schema.Array(Schema.String),
  otherNeed: Schema.String,
  otherNeedOpen: Schema.Boolean,
  preferencesPersisted: Schema.Boolean,
  paidRevealAcked: Schema.Boolean,
  platformsConfirmed: Schema.Boolean,
  connectedPlatform: Schema.NullOr(Schema.String),
  submitting: Schema.Boolean,
  submitted: Schema.Boolean,
  submissionError: Schema.NullOr(Schema.String),
  /** Set once the page hands the pricing stages back to React. */
  handedOff: Schema.Boolean,
  devSkipping: Schema.Boolean,
  composerHeight: Schema.Number,
});

export type OnboardingModel = typeof OnboardingModel.Type;

export const OnboardingMessage = UiSchema.TaggedEnum({
  SyncedUser: {
    userId: Schema.String,
    name: Schema.String,
    email: Schema.String,
    completed: Schema.Boolean,
    profession: Schema.String,
    needs: Schema.Array(Schema.String),
    otherNeed: Schema.String,
  },
  SubscriptionResolved: {},
  NothingChanged: {},

  AdvancedIntroScene: { scene: Schema.Literals(["2", "3"]) },
  HandedIntroOff: {},
  FinishedIntro: {},

  SelectedProfession: { value: Schema.String },
  SubmittedProfession: {},
  ToggledNeed: { value: Schema.String },
  ToggledOtherNeed: {},
  ChangedOtherNeed: { value: Schema.String },
  SubmittedNeeds: {},

  SucceededSavePreferences: {},
  FailedSavePreferences: { message: Schema.String },

  ConnectedPlatform: { platform: Schema.String },
  SkippedPlatforms: {},

  SubmittedOnboarding: {},
  SucceededSubmitOnboarding: {
    conversationId: Schema.NullOr(Schema.String),
  },
  FailedSubmitOnboarding: { message: Schema.String },

  PressedDevSkip: {},
  SucceededDevSkip: {},
  FailedDevSkip: { message: Schema.String },

  HandedOffToReact: {},
  HandedOff: {},
  MeasuredComposer: { height: Schema.Number },
});

export type OnboardingMessage = typeof OnboardingMessage.Type;
export type OnboardingH = H<OnboardingMessage>;

export const initialOnboardingModel: OnboardingModel = {
  userId: "",
  name: "",
  email: "",
  completed: false,
  hydratedFor: "",
  introSeen: null,
  introScene: "1",
  introExiting: false,
  responses: {},
  questionIndex: 0,
  draftProfession: null,
  selectedNeeds: [],
  otherNeed: "",
  otherNeedOpen: false,
  preferencesPersisted: false,
  paidRevealAcked: false,
  platformsConfirmed: false,
  connectedPlatform: null,
  submitting: false,
  submitted: false,
  submissionError: null,
  handedOff: false,
  devSkipping: false,
  composerHeight: 0,
};

export const stageOf = (
  model: OnboardingModel,
  subscription: AsyncResult.AsyncResult<SubscriptionStatus, ApiError>,
): OnboardingStage => {
  if (model.questionIndex < QUESTIONS.length) return "questions";
  const status = AsyncResult.getOrElse(subscription, () => undefined);
  if (status === undefined || status.plan_type !== "pro") return "payment";
  if (!model.paidRevealAcked) return "paidReveal";
  if (!model.platformsConfirmed) return "platformPick";
  return "chat";
};

export const progressOf = (
  model: OnboardingModel,
  stage: OnboardingStage,
): number => {
  if (stage === "questions") return model.questionIndex;
  const stageProgress: Readonly<Record<OnboardingStage, number>> = {
    questions: 0,
    payment: 2,
    paidReveal: 3,
    platformPick: 4,
    chat: 5,
  };
  return stageProgress[stage];
};

export const isAtNeedsCap = (model: OnboardingModel): boolean =>
  model.selectedNeeds.length + (model.otherNeedOpen ? 1 : 0) >=
  NEEDS_MAX_SELECTION;

export const canSubmitNeeds = (model: OnboardingModel): boolean =>
  model.selectedNeeds.length >= NEEDS_MIN_SELECTION ||
  model.otherNeed.trim() !== "";

const answerFor = (
  model: OnboardingModel,
  fieldName: string,
): string | null => {
  if (fieldName === FIELD_NAMES.NEEDS) {
    if (model.questionIndex < QUESTIONS.length) return null;
    const labels = model.selectedNeeds.flatMap((need) => {
      const label = NEED_LABELS[need];
      return label === undefined ? [] : [label];
    });
    const other = model.otherNeed.trim();
    if (other !== "") labels.push(other);
    return labels.length === 0 ? null : labels.join(", ");
  }
  const raw = model.responses[fieldName];
  if (raw === undefined) return null;
  if (fieldName === FIELD_NAMES.PROFESSION) {
    return (
      PROFESSION_OPTIONS.find((option) => option.value === raw)?.label ?? raw
    );
  }
  return raw;
};

export const transcriptOf = (
  model: OnboardingModel,
  firstName: string | undefined,
): readonly TranscriptMessage[] => {
  const messages: TranscriptMessage[] = [];
  const upTo = Math.min(model.questionIndex + 1, QUESTIONS.length);
  for (let index = 0; index < upTo; index++) {
    const question = QUESTIONS[index];
    if (question === undefined) continue;
    messages.push({
      id: question.id,
      type: "bot",
      content: question.lines({
        profession: model.responses[FIELD_NAMES.PROFESSION],
        firstName,
      }),
    });
    const answer = answerFor(model, question.fieldName);
    if (answer !== null) {
      messages.push({
        id: `user-${question.id}`,
        type: "user",
        content: [answer],
      });
    }
  }
  return messages;
};

const persistedOf = (model: OnboardingModel): PersistedState => ({
  responses: model.responses,
  questionIndex: model.questionIndex,
  selectedNeeds: [...model.selectedNeeds],
  otherNeed: model.otherNeed,
  preferencesPersisted: model.preferencesPersisted,
  paidRevealAcked: model.paidRevealAcked,
  platformsConfirmed: model.platformsConfirmed,
  connectedPlatform: model.connectedPlatform,
});

/**
 * React's persistence effect writes the wizard blob after every reducer
 * change; this page writes the same blob at the same transition points.
 */
export const remember = (model: OnboardingModel): void => {
  savePersistedState(model.userId, persistedOf(model));
};

export const draftFromPreferences = (message: {
  readonly profession: string;
  readonly needs: readonly string[];
  readonly otherNeed: string;
}): Partial<OnboardingModel> | null => {
  if (message.profession === "") return null;
  const otherNeed = message.otherNeed;
  return {
    responses: { [FIELD_NAMES.PROFESSION]: message.profession },
    questionIndex: QUESTIONS.length,
    selectedNeeds: message.needs.filter(isKnownNeed),
    otherNeed,
    otherNeedOpen: otherNeed !== "",
    preferencesPersisted: true,
  };
};

import { Command, Component, Mount, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Queue, Schema, Stream } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import { glyph } from "./icons";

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

// ---------------------------------------------------------------------------
// Copy
// ---------------------------------------------------------------------------

export const FIELD_NAMES = {
  PROFESSION: "profession",
  NEEDS: "needs",
} as const;

export const NEEDS_MIN_SELECTION = 1;
export const NEEDS_MAX_SELECTION = 3;
export const PROFESSION_MAX_LENGTH = 80;
export const OTHER_NEED_MAX_LENGTH = 120;

export const OTHER_PROFESSION = "other";
export const OTHER_NEED = "something_else";

export interface Option {
  readonly value: string;
  readonly label: string;
}

export const PROFESSION_OPTIONS: readonly Option[] = [
  { label: "Founder / CEO", value: "founder" },
  { label: "Executive", value: "executive" },
  { label: "Sales", value: "sales" },
  { label: "Product", value: "product" },
  { label: "Creative", value: "creative" },
  { label: "Engineering", value: "engineering" },
  { label: "Marketing", value: "marketing" },
  { label: "Finance", value: "finance" },
  { label: "Student", value: "student" },
  { label: "Other", value: "other" },
];

export const NEED_OPTIONS: readonly Option[] = [
  { value: "inbox", label: "Inbox out of control" },
  { value: "calendar", label: "Walking into meetings cold" },
  { value: "mornings", label: "Mornings start behind" },
  { value: "reminders", label: "Things I keep forgetting" },
  { value: "grunt_work", label: "Grunt work every week" },
  { value: "tools", label: "Too many tools to juggle" },
];

export const ROLE_NEED_OPTIONS: Readonly<Record<string, readonly Option[]>> = {
  founder: [
    { value: "founder_team_updates", label: "Team updates I chase" },
    { value: "founder_competitors", label: "Competitors I never track" },
  ],
  executive: [
    { value: "executive_reports", label: "Reports I never read" },
    { value: "executive_decisions", label: "Decisions piling up" },
  ],
  sales: [
    { value: "sales_leads", label: "Leads going cold" },
    { value: "sales_call_research", label: "Research before every call" },
  ],
  product: [
    { value: "product_feedback", label: "Feedback scattered everywhere" },
    { value: "product_specs", label: "Specs that take forever" },
  ],
  marketing: [
    { value: "marketing_content", label: "Content always behind" },
    { value: "marketing_reports", label: "Reports by hand" },
  ],
  engineering: [
    { value: "engineering_prs", label: "PRs waiting on me" },
    { value: "engineering_notifications", label: "Drowning in notifications" },
  ],
  finance: [
    { value: "finance_numbers", label: "Chasing people for numbers" },
    { value: "finance_reports", label: "Same report every week" },
  ],
  creative: [
    { value: "creative_revisions", label: "Client revisions piling up" },
    { value: "creative_deadlines", label: "Deadlines sneaking up" },
  ],
  student: [
    { value: "student_assignments", label: "Assignments piling up" },
    { value: "student_exams", label: "Exams I'm not ready for" },
  ],
};

export const OTHER_NEED_OPTION: Option = {
  value: OTHER_NEED,
  label: "Something else",
};

const ALL_NEED_OPTIONS: readonly Option[] = [
  ...NEED_OPTIONS,
  ...Object.values(ROLE_NEED_OPTIONS).flat(),
];

export const NEED_LABELS: Readonly<Record<string, string>> = Object.fromEntries(
  ALL_NEED_OPTIONS.map((option) => [option.value, option.label]),
);

const ROLE_PHRASES: Readonly<Record<string, string>> = {
  founder: "a founder",
  executive: "an executive",
  sales: "in sales",
  product: "in product",
  creative: "a creative",
  engineering: "an engineer",
  marketing: "in marketing",
  finance: "in finance",
  student: "a student",
};

export const isKnownNeed = (value: string): boolean =>
  NEED_LABELS[value] !== undefined;

export const isListedProfession = (value: string): boolean =>
  value !== OTHER_PROFESSION &&
  PROFESSION_OPTIONS.some((option) => option.value === value);

export const needOptionsFor = (
  profession: string | null,
): readonly Option[] => {
  const role = profession === null ? undefined : ROLE_NEED_OPTIONS[profession];
  return role === undefined ? NEED_OPTIONS : [...role, ...NEED_OPTIONS];
};

const isRoleNeed = (value: string): boolean =>
  !NEED_OPTIONS.some((option) => option.value === value) && isKnownNeed(value);

export const needsHint = (picksLeft: number): string =>
  picksLeft > 0
    ? `${picksLeft} left`
    : "Don't worry, you can hand me more later.";

const professionAck = (profession: string | undefined): string => {
  const listed =
    profession !== undefined && isListedProfession(profession)
      ? PROFESSION_OPTIONS.find((option) => option.value === profession)?.label
      : undefined;
  return listed === undefined
    ? "Got it."
    : `${listed.split(" / ")[0]}, got it.`;
};

export interface Question {
  readonly id: string;
  readonly fieldName: string;
  readonly lines: (options: {
    readonly profession: string | undefined;
    readonly firstName: string | undefined;
  }) => readonly string[];
}

export const QUESTIONS: readonly Question[] = [
  {
    id: "1",
    fieldName: FIELD_NAMES.PROFESSION,
    lines: ({ firstName }) => [
      firstName
        ? `Hey ${firstName}! I'm GAIA. Nice to meet you.`
        : "Hey! I'm GAIA. Nice to meet you.",
      "Think about everything you did yesterday. Email, calendar, meetings, sure, that's the obvious stuff.",
      "But also the research, the chasing people, the spreadsheet, the booking, that one thing you do every week and hate. I do all of that. Not you.",
      "So, what do you do for work?",
    ],
  },
  {
    id: "2",
    fieldName: FIELD_NAMES.NEEDS,
    lines: ({ profession }) => [
      professionAck(profession),
      "What do you want off your plate first? Pick up to three.",
    ],
  },
];

export const PLATFORM_INTRO_LINES: readonly string[] = [
  "Last thing! Which app do you basically live in?",
  "That's where I'll be. Send me anything from anywhere, one text and it's handled. And if something needs you, I'll text you first.",
];

export const FINISHING_MESSAGE = "One sec, starting our first chat…";
export const FINISH_FAILED_MESSAGE =
  "Hmm, I couldn't finish setting up our chat. Mind trying again?";
export const FINISH_CTA_LABEL = "Start chatting";
export const FINISH_RETRY_LABEL = "Try again";

/** GAIA's bots on hosted GAIA; Slack and Discord link from Settings. */
const HOSTED_PLATFORMS = ["telegram", "whatsapp", "imessage"] as const;

type BotPlatform = (typeof HOSTED_PLATFORMS)[number];

const PLATFORM_LABELS: Readonly<Record<BotPlatform, string>> = {
  telegram: "Telegram",
  whatsapp: "WhatsApp",
  imessage: "iMessage",
};

const PLATFORM_ICONS: Readonly<Record<BotPlatform, string>> = {
  telegram: "/images/icons/macos/telegram.webp",
  whatsapp: "/images/icons/macos/whatsapp.webp",
  imessage: "/images/icons/macos/imessage.webp",
};

/** `BOT_LINKS` from `features/bots/constants.ts`, for host's bots. */
const PLATFORM_LINKS: Readonly<Record<BotPlatform, string>> = {
  telegram: "https://t.me/heygaia_bot",
  whatsapp: "https://wa.me/12762088737",
  imessage: "/settings/linked-accounts",
};

export const PROGRESS_TOTAL_STEPS = 5;

export const messageBreakToken = "<NEW_MESSAGE_BREAK>";

/** `remark-smartypants` turns apostrophes into the typographic mark. */
const typographic = (text: string): string => text.replace(/'/g, "\u2019");

export const firstNameOf = (
  name: string,
  email: string,
): string | undefined => {
  const trimmed = name.trim();
  if (trimmed === "" || trimmed.includes("@") || trimmed === email) {
    return undefined;
  }
  const [first] = trimmed.split(/\s+/);
  return first === undefined || first === "" ? undefined : first;
};

/** The API's timezone for the submission; invalid zones fall back to UTC. */
export const browserTimezone = (): string => {
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (zone !== undefined && zone !== "") {
      new Intl.DateTimeFormat("en-US", { timeZone: zone });
      return zone;
    }
  } catch {
    // Fall through to UTC, as the web helper does.
  }
  return "UTC";
};

// ---------------------------------------------------------------------------
// Persistence
// ---------------------------------------------------------------------------

const STORAGE_KEY_PREFIX = "gaia-onboarding-state-v3";
const INTRO_SEEN_PREFIX = "gaia.onboarding.introSeen";

interface PersistedState {
  responses: Record<string, string>;
  questionIndex: number;
  selectedNeeds: string[];
  otherNeed: string;
  preferencesPersisted: boolean;
  paidRevealAcked: boolean;
  platformsConfirmed: boolean;
  connectedPlatform: string | null;
}

export const loadPersistedState = (
  userId: string,
): Partial<PersistedState> | null => {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(`${STORAGE_KEY_PREFIX}:${userId}`);
    if (raw === null) return null;
    const parsed = JSON.parse(raw) as Partial<PersistedState>;
    const otherNeed = parsed.otherNeed ?? "";
    return {
      responses: parsed.responses ?? {},
      questionIndex: parsed.questionIndex ?? 0,
      selectedNeeds: (parsed.selectedNeeds ?? []).filter(isKnownNeed),
      otherNeed,
      preferencesPersisted: parsed.preferencesPersisted ?? false,
      paidRevealAcked: parsed.paidRevealAcked ?? false,
      platformsConfirmed:
        parsed.platformsConfirmed ?? !!parsed.connectedPlatform,
      connectedPlatform: parsed.connectedPlatform ?? null,
    };
  } catch {
    return null;
  }
};

export const savePersistedState = (
  userId: string,
  state: PersistedState,
): void => {
  if (typeof window === "undefined" || userId === "") return;
  try {
    window.localStorage.setItem(
      `${STORAGE_KEY_PREFIX}:${userId}`,
      JSON.stringify(state),
    );
  } catch {
    // Persistence is best-effort, as in the React wizard.
  }
};

export const clearPersistedState = (userId: string): void => {
  if (typeof window === "undefined" || userId === "") return;
  try {
    window.localStorage.removeItem(`${STORAGE_KEY_PREFIX}:${userId}`);
  } catch {
    // Persistence is best-effort, as in the React wizard.
  }
};

export const loadIntroSeen = (userId: string): boolean => {
  if (typeof window === "undefined" || userId === "") return false;
  try {
    return (
      window.localStorage.getItem(`${INTRO_SEEN_PREFIX}.${userId}`) === "1"
    );
  } catch {
    return false;
  }
};

export const saveIntroSeen = (userId: string): void => {
  if (typeof window === "undefined" || userId === "") return;
  try {
    window.localStorage.setItem(`${INTRO_SEEN_PREFIX}.${userId}`, "1");
  } catch {
    // Persistence is best-effort, as in the React wizard.
  }
};

// ---------------------------------------------------------------------------
// Model
// ---------------------------------------------------------------------------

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

type OnboardingMessage = typeof OnboardingMessage.Type;
type OnboardingH = H<OnboardingMessage>;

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

interface TranscriptMessage {
  readonly id: string;
  readonly type: "bot" | "user";
  readonly content: readonly string[];
}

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
const remember = (model: OnboardingModel): void => {
  savePersistedState(model.userId, persistedOf(model));
};

const draftFromPreferences = (message: {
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

// ---------------------------------------------------------------------------
// Query
// ---------------------------------------------------------------------------

/** The subset of `GET /user/me` this page reads. */
export const OnboardingUser = Schema.Struct({
  user_id: Schema.String,
  name: Schema.optionalKey(Schema.NullOr(Schema.String)),
  email: Schema.optionalKey(Schema.NullOr(Schema.String)),
  onboarding: Schema.optionalKey(
    Schema.Struct({
      completed: Schema.Boolean,
      preferences: Schema.optionalKey(
        Schema.Struct({
          profession: Schema.optionalKey(Schema.NullOr(Schema.String)),
          needs: Schema.optionalKey(Schema.NullOr(Schema.Array(Schema.String))),
          other_need: Schema.optionalKey(Schema.NullOr(Schema.String)),
        }),
      ),
      getting_started_conversation_id: Schema.optionalKey(
        Schema.NullOr(Schema.String),
      ),
    }),
  ),
});

export type OnboardingUser = typeof OnboardingUser.Type;

/** The subset of `GET /payments/subscription-status` the stage gate reads. */
export const SubscriptionStatus = Schema.Struct({
  is_subscribed: Schema.Boolean,
  plan_type: Schema.optionalKey(Schema.NullOr(Schema.String)),
});

export type SubscriptionStatus = typeof SubscriptionStatus.Type;

export const SubmitOnboardingResponse = Schema.Struct({
  success: Schema.Boolean,
});

export class GetOnboardingUser extends Query.Service<GetOnboardingUser>()(
  "Onboarding/GetUser",
  {
    success: OnboardingUser,
    error: ApiError,
    // React's `useCurrentUser` never restales: a save patches it.
    staleTime: "Infinity",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/user/me", { method: "GET" }, OnboardingUser);
    }),
  );
}

export class GetSubscriptionStatus extends Query.Service<GetSubscriptionStatus>()(
  "Onboarding/GetSubscriptionStatus",
  {
    success: SubscriptionStatus,
    error: ApiError,
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request(
          "/payments/subscription-status",
          { method: "GET" },
          SubscriptionStatus,
        );
    }),
  );
}

// ---------------------------------------------------------------------------
// Commands
// ---------------------------------------------------------------------------

/** React's one-second-ish intro beat, split into the scene's own durations. */
export class WaitSceneOne extends Command.Service<WaitSceneOne>()(
  "Onboarding/WaitSceneOne",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(() =>
    Effect.sleep("2 seconds").pipe(
      Effect.as(OnboardingMessage.AdvancedIntroScene({ scene: "2" })),
    ),
  );
}

export class WaitSceneTwo extends Command.Service<WaitSceneTwo>()(
  "Onboarding/WaitSceneTwo",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(() =>
    Effect.sleep("1550 millis").pipe(
      Effect.as(OnboardingMessage.AdvancedIntroScene({ scene: "3" })),
    ),
  );
}

export class WaitSceneThree extends Command.Service<WaitSceneThree>()(
  "Onboarding/WaitSceneThree",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(() =>
    Effect.sleep("80 millis").pipe(
      Effect.as(OnboardingMessage.HandedIntroOff()),
    ),
  );
}

export class WaitIntroExit extends Command.Service<WaitIntroExit>()(
  "Onboarding/WaitIntroExit",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(() =>
    Effect.sleep("900 millis").pipe(
      Effect.as(OnboardingMessage.FinishedIntro()),
    ),
  );
}

/** The PATCH body React sends; an empty other need is omitted. */
export const preferencesBody = (args: {
  readonly profession: string;
  readonly needs: readonly string[];
  readonly otherNeed: string;
}): string =>
  JSON.stringify({
    profession: args.profession,
    needs: args.needs,
    ...(args.otherNeed === "" ? {} : { other_need: args.otherNeed }),
  });

/** The final `POST /onboarding` body React sends. */
export const submitBody = (args: {
  readonly profession: string;
  readonly needs: readonly string[];
  readonly otherNeed: string;
  readonly timezone: string;
}): string =>
  JSON.stringify({
    profession: args.profession,
    needs: args.needs,
    ...(args.otherNeed === "" ? {} : { other_need: args.otherNeed }),
    timezone: args.timezone,
  });

export class SaveOnboardingPreferences extends Command.Service<SaveOnboardingPreferences>()(
  "Onboarding/SavePreferences",
  {
    args: {
      profession: Schema.String,
      needs: Schema.Array(Schema.String),
      otherNeed: Schema.String,
    },
    success: OnboardingMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({
        profession,
        needs,
        otherNeed,
      }: {
        readonly profession: string;
        readonly needs: readonly string[];
        readonly otherNeed: string;
      }) =>
        api
          .request(
            "/onboarding/preferences",
            {
              method: "PATCH",
              body: preferencesBody({ profession, needs, otherNeed }),
            },
            Schema.Struct({ success: Schema.Boolean }),
          )
          .pipe(
            Effect.match({
              onSuccess: () => OnboardingMessage.SucceededSavePreferences(),
              onFailure: (error) =>
                OnboardingMessage.FailedSavePreferences({
                  message: error.message,
                }),
            }),
          );
    }),
  );
}

export class SubmitOnboarding extends Command.Service<SubmitOnboarding>()(
  "Onboarding/SubmitOnboarding",
  {
    args: {
      profession: Schema.String,
      needs: Schema.Array(Schema.String),
      otherNeed: Schema.String,
      timezone: Schema.String,
    },
    success: OnboardingMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({
        profession,
        needs,
        otherNeed,
        timezone,
      }: {
        readonly profession: string;
        readonly needs: readonly string[];
        readonly otherNeed: string;
        readonly timezone: string;
      }) =>
        api
          .request(
            "/onboarding",
            {
              method: "POST",
              body: submitBody({ profession, needs, otherNeed, timezone }),
            },
            SubmitOnboardingResponse,
          )
          .pipe(
            Effect.flatMap((response) => {
              if (!response.success) {
                return Effect.fail(
                  new ApiError({
                    status: 200,
                    message: "Failed to complete onboarding",
                  }),
                );
              }
              // React invalidates `GET /user/me` and lets the onboarding guard
              // land on the seeded conversation; read the processed user the
              // same way, then take its redirect.
              return api
                .request("/user/me", { method: "GET" }, OnboardingUser)
                .pipe(
                  Effect.match({
                    onSuccess: (user) => ({
                      conversationId:
                        user.onboarding?.getting_started_conversation_id ??
                        null,
                    }),
                    onFailure: () => ({ conversationId: null }),
                  }),
                );
            }),
            Effect.map(({ conversationId }) => {
              if (typeof window !== "undefined") {
                window.location.replace(
                  conversationId === null ? "/c" : `/c/${conversationId}`,
                );
              }
              return OnboardingMessage.SucceededSubmitOnboarding({
                conversationId,
              });
            }),
            Effect.match({
              onSuccess: (message) => message,
              onFailure: (error) =>
                OnboardingMessage.FailedSubmitOnboarding({
                  message: error.message,
                }),
            }),
          );
    }),
  );
}

export class DevSkipOnboarding extends Command.Service<DevSkipOnboarding>()(
  "Onboarding/DevSkip",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request(
            "/onboarding",
            {
              method: "POST",
              body: JSON.stringify({
                profession: "engineering",
                needs: ["inbox", "engineering_prs"],
                timezone: browserTimezone(),
              }),
            },
            Schema.Struct({ success: Schema.Boolean }),
          )
          .pipe(
            Effect.flatMap((response) =>
              response.success
                ? Effect.sync(() => {
                    if (typeof window !== "undefined") {
                      window.location.assign("/c");
                    }
                    return OnboardingMessage.SucceededDevSkip();
                  })
                : Effect.fail(
                    new ApiError({
                      status: 200,
                      message: "Dev skip failed",
                    }),
                  ),
            ),
            Effect.match({
              onSuccess: (message) => message,
              onFailure: (error) =>
                OnboardingMessage.FailedDevSkip({ message: error.message }),
            }),
          );
    }),
  );
}

export class HandOffToReactOnboarding extends Command.Service<HandOffToReactOnboarding>()(
  "Onboarding/HandOffToReact",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(() =>
    Effect.sync(() => {
      if (typeof window !== "undefined") {
        window.location.replace("/onboarding");
      }
      return OnboardingMessage.HandedOffToReact();
    }),
  );
}

export const MeasureComposer = Mount.makeStream(
  "Onboarding/MeasureComposer",
  {},
  (node: HTMLElement) =>
    Stream.callback<{ readonly height: number }>((queue) => {
      const emit = () =>
        Queue.offerUnsafe(queue, {
          height: node.getBoundingClientRect().height,
        });

      return Effect.gen(function* () {
        yield* Effect.acquireRelease(
          Effect.sync(() => {
            if (typeof ResizeObserver === "undefined") return null;
            const observer = new ResizeObserver(() => emit());
            observer.observe(node);
            return observer;
          }),
          (observer) => Effect.sync(() => observer?.disconnect()),
        );
        emit();
        yield* Effect.never;
      });
    }),
);

/** The intro's per-character and per-word reveal, as the React variants run it. */
export const AnimateIntroScene = Mount.make(
  "Onboarding/AnimateIntroScene",
  { args: { kind: Schema.Literals(["char", "word"]) } },
  (node: HTMLElement, { kind }) =>
    Effect.sync(() => {
      if (
        typeof window === "undefined" ||
        typeof node.animate !== "function" ||
        window.matchMedia("(prefers-reduced-motion: reduce)").matches
      ) {
        return Component.noop;
      }
      const items = Array.from(
        node.querySelectorAll<HTMLElement>("[data-intro-item]"),
      );
      items.forEach((item, index) => {
        const isChar = kind === "char";
        const delay = isChar
          ? Number(item.dataset.introIndex ?? index) * 25
          : index * 100;
        item.animate(
          [
            {
              opacity: 0,
              transform: `translateY(${isChar ? 16 : 8}px)`,
              filter: `blur(${isChar ? 9 : 8}px)`,
            },
            { opacity: 1, transform: "translateY(0px)", filter: "blur(0px)" },
          ],
          {
            duration: isChar ? 900 : 600,
            delay,
            easing: isChar
              ? "cubic-bezier(0.22,1,0.36,1)"
              : "cubic-bezier(0.16,1,0.3,1)",
            fill: "both",
          },
        );
      });
      return Component.noop;
    }),
);

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

const TINTS = {
  rose: {
    idle: "bg-rose-400/15 text-rose-200",
    active: "bg-rose-300 text-rose-950",
  },
  amber: {
    idle: "bg-amber-400/15 text-amber-200",
    active: "bg-amber-300 text-amber-950",
  },
  emerald: {
    idle: "bg-emerald-400/15 text-emerald-200",
    active: "bg-emerald-300 text-emerald-950",
  },
  violet: {
    idle: "bg-violet-400/15 text-violet-200",
    active: "bg-violet-300 text-violet-950",
  },
  pink: {
    idle: "bg-pink-400/15 text-pink-200",
    active: "bg-pink-300 text-pink-950",
  },
  sky: {
    idle: "bg-sky-400/15 text-sky-200",
    active: "bg-sky-300 text-sky-950",
  },
  orange: {
    idle: "bg-orange-400/15 text-orange-200",
    active: "bg-orange-300 text-orange-950",
  },
  teal: {
    idle: "bg-teal-400/15 text-teal-200",
    active: "bg-teal-300 text-teal-950",
  },
  indigo: {
    idle: "bg-indigo-400/15 text-indigo-200",
    active: "bg-indigo-300 text-indigo-950",
  },
  fuchsia: {
    idle: "bg-fuchsia-400/15 text-fuchsia-200",
    active: "bg-fuchsia-300 text-fuchsia-950",
  },
} as const;

const OPTION_STYLE: Readonly<
  Record<string, { readonly glyph: string; readonly tint: keyof typeof TINTS }>
> = {
  founder: { glyph: "Rocket01", tint: "rose" },
  executive: { glyph: "Briefcase01", tint: "amber" },
  sales: { glyph: "UserMultiple", tint: "emerald" },
  product: { glyph: "Puzzle", tint: "violet" },
  creative: { glyph: "PaintBoard", tint: "pink" },
  engineering: { glyph: "Code", tint: "sky" },
  marketing: { glyph: "Megaphone01", tint: "orange" },
  finance: { glyph: "ChartIncrease", tint: "teal" },
  student: { glyph: "Mortarboard01", tint: "indigo" },
  other: { glyph: "Sparkles", tint: "fuchsia" },

  inbox: { glyph: "Inbox", tint: "sky" },
  calendar: { glyph: "Calendar01", tint: "violet" },
  mornings: { glyph: "Sunrise", tint: "amber" },
  reminders: { glyph: "AlarmClock", tint: "emerald" },
  grunt_work: { glyph: "WorkflowSquare01", tint: "orange" },
  tools: { glyph: "Layers01", tint: "teal" },
  something_else: { glyph: "PencilEdit01", tint: "indigo" },

  founder_team_updates: { glyph: "UserGroup", tint: "rose" },
  founder_competitors: { glyph: "Telescope", tint: "fuchsia" },
  executive_reports: { glyph: "File01", tint: "amber" },
  executive_decisions: { glyph: "Flag01", tint: "rose" },
  sales_leads: { glyph: "Target01", tint: "emerald" },
  sales_call_research: { glyph: "Search01", tint: "teal" },
  product_feedback: { glyph: "Comment01", tint: "violet" },
  product_specs: { glyph: "TaskEdit01", tint: "pink" },
  marketing_content: { glyph: "PencilEdit02", tint: "orange" },
  marketing_reports: { glyph: "ChartBarLine", tint: "amber" },
  engineering_prs: { glyph: "GitPullRequest", tint: "sky" },
  engineering_notifications: { glyph: "Notification01", tint: "rose" },
  finance_numbers: { glyph: "UserCheck01", tint: "teal" },
  finance_reports: { glyph: "Analytics01", tint: "emerald" },
  creative_revisions: { glyph: "Message01", tint: "pink" },
  creative_deadlines: { glyph: "Hourglass", tint: "orange" },
  student_assignments: { glyph: "CheckList", tint: "indigo" },
  student_exams: { glyph: "BookOpen01", tint: "violet" },
};

// ---------------------------------------------------------------------------
// Class strings
// ---------------------------------------------------------------------------

// HeroUI `Chip` size="lg" radius="full" variant="flat" color="default"; each
// caller's `classNames.base` replaces the tint through tailwind-merge.
const CHIP_BASE =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 rounded-full";
const CHIP_CONTENT = "flex-1 text-inherit px-2 font-medium";
const CHIP_DISABLED = "opacity-disabled pointer-events-none";
const CHIP_ICON = "max-h-[80%] size-4 shrink-0";
const CHIP_END_ICON = "max-h-[80%] size-3.5 shrink-0";

// HeroUI `Button` size="md" radius="full" variant="flat" color="default".
const BUTTON_FLAT_MD =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 data-[hover=true]:opacity-hover";

// HeroUI `Button` size="sm" radius="full" variant="flat" color="warning".
const BUTTON_FLAT_WARNING_SM =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 text-tiny gap-2 rounded-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-warning/20 text-warning-700 dark:text-warning data-[hover=true]:opacity-hover";

/** `RaisedButton` with onboarding's `#00bbff`, merged as `cn` resolves it. */
const CTA_CLASS =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80";

/** `RaisedButton color="black" className="pr-3 pl-2"`, merged as `cn` resolves it. */
const PLATFORM_BUTTON_CLASS =
  "before:hidden hover:scale-[0.98] inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground hover:bg-primary/90 border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:border-white/40 before:bg-gradient-to-b before:from-white/20 before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl pr-3 pl-2";

// HeroUI `Input` variant="flat" size="sm" radius="lg" without a label: the
// label placement resolves to `outside`, so the base keeps its outside slot.
const INPUT_BASE =
  "group flex flex-col data-[hidden=true]:hidden w-full relative justify-end data-[has-label=true]:mt-[calc(var(--heroui-font-size-small)_+_8px)] max-w-56";
const INPUT_MAIN_WRAPPER = "h-full flex flex-col";
const INPUT_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent flex-row items-center shadow-xs gap-3 bg-default-100 data-[hover=true]:bg-default-200 group-data-[focus=true]:bg-default-100 h-8 min-h-8 px-2 rounded-large transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background";
const INPUT_INNER_WRAPPER = "inline-flex w-full items-center h-full box-border";
const INPUT_CLASS =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small group-data-[has-value=true]:text-default-foreground";
const INPUT_HELPER_WRAPPER =
  "hidden group-data-[has-helper=true]:flex p-1 relative flex-col gap-1.5";

// `MarkdownRenderer`'s two colour sets: chat bubbles invert on dark, the
// user bubble passes `lightBackground`.
const PROSE_BOT_CLASS =
  "prose fadein-style max-w-none dark:prose-invert text-white";
const PROSE_USER_CLASS =
  "prose fadein-style max-w-none text-black [--tw-prose-body:#000] [--tw-prose-headings:#000] [--tw-prose-bold:#000] [--tw-prose-links:#000] [--tw-prose-code:#000]";

// Streamdown's own block wrapper, inside the prose container it is given.
const MARKDOWN_WRAPPER =
  "space-y-4 whitespace-normal [&>*:first-child]:mt-0 [&>*:last-child]:mb-0";

// `BlurStack` from `components/ui/blur-stack.tsx`, as raw CSS so the
// `-webkit-backdrop-filter` pair stays byte-exact. The shell passes the
// top config for the top edge and `BlurStack`'s default for the bottom.
interface BlurLayer {
  readonly blur: number;
  readonly maskStops: readonly [number, number, number, number];
}

const TOP_BLUR_LAYERS: readonly BlurLayer[] = [
  { blur: 0.5, maskStops: [62.5, 75, 87.5, 100] },
  { blur: 1, maskStops: [50, 62.5, 75, 87.5] },
  { blur: 2, maskStops: [37.5, 50, 62.5, 75] },
  { blur: 4, maskStops: [25, 37.5, 50, 62.5] },
  { blur: 8, maskStops: [12.5, 25, 37.5, 50] },
  { blur: 16, maskStops: [0, 12.5, 25, 37.5] },
  { blur: 32, maskStops: [0, 0, 12.5, 25] },
  { blur: 64, maskStops: [0, 0, 0, 12.5] },
];

const BOTTOM_BLUR_LAYERS: readonly BlurLayer[] = [
  { blur: 0.5, maskStops: [0, 12.5, 25, 37.5] },
  { blur: 1, maskStops: [12.5, 25, 37.5, 50] },
  { blur: 2, maskStops: [25, 37.5, 50, 62.5] },
  { blur: 4, maskStops: [37.5, 50, 62.5, 75] },
  { blur: 8, maskStops: [50, 62.5, 75, 87.5] },
  { blur: 16, maskStops: [62.5, 75, 87.5, 100] },
  { blur: 32, maskStops: [75, 87.5, 100, 100] },
  { blur: 64, maskStops: [87.5, 100, 100, 100] },
];

const BlurStack = (
  h: OnboardingH,
  className: string,
  layers: readonly BlurLayer[],
) =>
  h.div.class(className).children(
    h.div.attr("style", "position:absolute;inset:0;overflow:hidden").children(
      layers.map((layer, index) => {
        const [start, solidStart, solidEnd, end] = layer.maskStops;
        const mask = `linear-gradient(rgba(0,0,0,0) ${start}%, rgb(0,0,0) ${solidStart}%, rgb(0,0,0) ${solidEnd}%, rgba(0,0,0,0) ${end}%)`;
        return h.div
          .key(`blur-${index}`)
          .attr(
            "style",
            [
              "opacity:1",
              "position:absolute",
              "inset:0",
              `z-index:${index + 1}`,
              `mask-image:${mask}`,
              "border-radius:0",
              "pointer-events:none",
              `backdrop-filter:blur(${layer.blur}px)`,
              `-webkit-backdrop-filter:blur(${layer.blur}px)`,
            ].join(";"),
          );
      }),
    ),
  );

// ---------------------------------------------------------------------------
// Chat bubbles
// ---------------------------------------------------------------------------

const BotAvatar = (h: OnboardingH) =>
  h.div
    .class("absolute bottom-0 left-0 z-5 transition duration-900 max-md:hidden")
    .children(
      h.img
        .attr("alt", "GAIA Logo")
        .attr("src", "/images/logos/logo.webp")
        .attr("width", "30")
        .attr("height", "30"),
    );

const BotFooter = (h: OnboardingH) =>
  h.div
    .class("ml-10.75 flex flex-col")
    .children(
      h.div
        .attr("style", "opacity:1;visibility:visible")
        .class("flex flex-col transition-all hidden"),
    );

const bubbleParts = (text: string): readonly string[] =>
  text
    .split(messageBreakToken)
    .map((part) => part.trim())
    .filter((part) => part.length > 0);

const markdownPart = (h: OnboardingH, part: string, className: string) =>
  h.div
    .class(className)
    .children(
      h.div
        .class("")
        .children(
          h.div
            .class("flex flex-col gap-3")
            .children(
              h.div
                .class(PROSE_BOT_CLASS)
                .children(
                  h.div
                    .class(MARKDOWN_WRAPPER)
                    .children(h.p().children(typographic(part))),
                ),
            ),
        ),
    );

const BotBubble = (h: OnboardingH, lines: readonly string[]) => {
  const text = lines.join(messageBreakToken);
  const parts = bubbleParts(text);
  return h.div
    .class(
      "max-sm:[&_.imessage-bubble]:max-w-full max-sm:[&_.imessage-bubble]:pr-3",
    )
    .children(
      h.div
        .attr("id", "")
        .class("relative flex flex-col")
        .children(
          h.div.class("relative").children(
            BotAvatar(h),
            h.div.class("chatbubblebot_parent pl-10.75 max-md:pl-0").children(
              h.div.class("flex w-full flex-col gap-2").children(
                h.div.class("chat_bubble_container").children(
                  h.div.class("flex flex-col").children(
                    parts.map((part, index) => {
                      const isSingle = parts.length === 1;
                      const isLast = index === parts.length - 1;
                      const grouped =
                        isSingle || isLast
                          ? "imessage-grouped-last"
                          : index === 0
                            ? "imessage-grouped-first mb-1.5"
                            : "imessage-grouped-middle mb-1.5";
                      return markdownPart(
                        h,
                        part,
                        `imessage-bubble imessage-from-them ${grouped}`,
                      ).key(`${index}`);
                    }),
                  ),
                ),
              ),
            ),
          ),
          BotFooter(h),
        ),
    );
};

const UserBubble = (h: OnboardingH, text: string) =>
  h.div
    .attr("style", "content-visibility:auto;contain-intrinsic-size:0 80px")
    .class("group flex w-full justify-end gap-3")
    .children(
      h.div.class("flex flex-col items-end gap-1").children(
        h.div
          .attr("id", "")
          .class("flex items-end gap-1")
          .children(
            h.div
              .class(
                "chat_bubble_container user transition-opacity duration-300 opacity-100",
              )
              .children(
                h.div
                  .class("relative imessage-bubble imessage-from-me")
                  .children(
                    h.div
                      .class("max-w-[30vw] select-text text-[15px]")
                      .children(
                        h.div
                          .class(PROSE_USER_CLASS)
                          .children(
                            h.div
                              .class(MARKDOWN_WRAPPER)
                              .children(h.p().children(typographic(text))),
                          ),
                      ),
                  ),
              ),
            h.div.class("min-w-10").children(
              h.span
                .attr("data-slot", "avatar")
                .class(
                  "relative flex size-8 shrink-0 overflow-hidden rounded-full rounded-full bg-black",
                )
                .children(
                  h.span
                    .attr("data-slot", "avatar-fallback")
                    .class(
                      "bg-muted flex size-full items-center justify-center rounded-full",
                    )
                    .children(
                      h.img
                        .attr("src", "/images/avatars/default.webp")
                        .attr("width", "35")
                        .attr("height", "35")
                        .attr("alt", "Default profile picture"),
                    ),
                ),
            ),
          ),
      ),
    );

const MessageBlock = (h: OnboardingH, message: TranscriptMessage) =>
  h.div
    .key(message.id)
    .class("mb-4")
    .children(
      message.type === "bot"
        ? BotBubble(h, message.content)
        : h.div
            .class("flex items-end justify-end gap-0")
            .children(UserBubble(h, message.content.join(messageBreakToken))),
    );

// ---------------------------------------------------------------------------
// Option chips
// ---------------------------------------------------------------------------

const OptionChip = (
  h: OnboardingH,
  option: Option,
  options: {
    readonly selected: boolean;
    readonly disabled: boolean;
    readonly note: string | null;
    readonly onSelect: () => OnboardingMessage;
  },
) => {
  const style = OPTION_STYLE[option.value];
  const tint = TINTS[style?.tint ?? "indigo"];
  const button = h.button
    .attr("type", "button")
    .attr("aria-pressed", options.selected ? "true" : "false")
    .class(
      `${CHIP_BASE} cursor-pointer ${
        options.selected ? tint.active : tint.idle
      }${options.disabled ? ` ${CHIP_DISABLED}` : ""}`,
    )
    .on("click", options.onSelect)
    .children(
      glyph(h, style?.glyph ?? "Sparkles", CHIP_ICON),
      h.span.class(CHIP_CONTENT).children(option.label),
      options.note === null ? null : glyph(h, "Sparkles", CHIP_END_ICON),
    );

  return h.div.key(option.value).children(
    h.span
      .attr(
        "style",
        `z-index:${options.selected ? 1 : 0};${
          options.selected ? "transform:scale(1.04)" : ""
        }`,
      )
      .class("relative inline-block")
      .children(button),
  );
};

const ChipRow = (
  h: OnboardingH,
  options: {
    readonly label: string;
    readonly items: readonly Option[];
    readonly isSelected: (value: string) => boolean;
    readonly isDisabled?: (value: string) => boolean;
    readonly note?: (value: string) => string | null;
    readonly onSelect: (value: string) => OnboardingMessage;
  },
) =>
  h
    .fieldset()
    .attr("aria-label", options.label)
    .class("flex w-full min-w-0 flex-wrap justify-end gap-2.5")
    .children(
      options.items.map((option) =>
        OptionChip(h, option, {
          selected: options.isSelected(option.value),
          disabled:
            !options.isSelected(option.value) &&
            (options.isDisabled?.(option.value) ?? false),
          note: options.note?.(option.value) ?? null,
          onSelect: () => options.onSelect(option.value),
        }),
      ),
    );

// ---------------------------------------------------------------------------
// Composer controls
// ---------------------------------------------------------------------------

const CtaButton = (
  h: OnboardingH,
  options: {
    readonly label: string;
    readonly disabled?: boolean;
    readonly onClick: () => OnboardingMessage;
  },
) =>
  h.button
    .disabled(options.disabled === true)
    .attr(
      "style",
      "background-color:#00bbff;color:#000000;border-color:rgba(0, 187, 255, 0.5);--hover-bg:rgba(0, 187, 255, 0.9);--border:rgba(255, 255, 255, 0.6);--gradient:rgba(255, 255, 255, 0.3);--shadow-color:rgba(0, 187, 255, 0.2);box-shadow:0 4px 5px 0px var(--shadow-color);transition:all 0.2s ease-in-out",
    )
    .class(CTA_CLASS)
    .on("click", options.onClick)
    .children(options.label, glyph(h, "CircleArrowRight02", "size-4"));

export const FocusOwnWords = Mount.make(
  "Onboarding/FocusOwnWords",
  {},
  (node: HTMLInputElement) =>
    Effect.sync(() => {
      node.focus();
      return Component.noop;
    }),
);

const OwnWordsInput = (
  h: OnboardingH,
  options: {
    readonly label: string;
    readonly placeholder: string;
    readonly maxLength: number;
    readonly value: string;
    readonly onChange: (value: string) => OnboardingMessage;
    readonly onSubmit: () => OnboardingMessage;
  },
) => {
  const remaining = options.maxLength - options.value.length;
  const isAtLimit = remaining <= 0;
  const showsCounter = remaining <= 10;
  const helper = isAtLimit
    ? h.div
        .attr("data-slot", "error-message")
        .class("text-tiny text-danger")
        .children(`Keep it under ${options.maxLength} characters`)
    : showsCounter
      ? h.div
          .attr("data-slot", "description")
          .class("text-tiny text-foreground-400")
          .children(`${options.value.length}/${options.maxLength}`)
      : null;

  return h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-has-label", "false")
    .attr("data-has-helper", helper === null ? "false" : "true")
    .attr("data-invalid", isAtLimit ? "true" : "false")
    .class(INPUT_BASE)
    .children(
      h.div
        .attr("data-slot", "main-wrapper")
        .class(INPUT_MAIN_WRAPPER)
        .children(
          h.div
            .attr("data-slot", "input-wrapper")
            .attr("data-hover", "false")
            .attr("data-focus", "false")
            .attr("data-focus-visible", "false")
            .attr("style", "cursor:text")
            .class(INPUT_WRAPPER)
            .children(
              h.div
                .attr("data-slot", "inner-wrapper")
                .class(INPUT_INNER_WRAPPER)
                .children(
                  h.input
                    .attr("type", "text")
                    .attr("data-slot", "input")
                    .attr("data-type", "text")
                    .attr(
                      "data-filled",
                      options.value === "" ? "false" : "true",
                    )
                    .attr("data-has-start-content", "false")
                    .attr("data-has-end-content", "false")
                    .attr("aria-label", options.label)
                    .attr("placeholder", options.placeholder)
                    .attr("maxlength", String(options.maxLength))
                    .attr("aria-invalid", isAtLimit ? "true" : "false")
                    .value(options.value)
                    .class(INPUT_CLASS)
                    .on("input", ({ value }) => options.onChange(value))
                    .on("keydown", ({ key, composing }) => {
                      if (composing) return undefined;
                      return key === "Enter" ? options.onSubmit() : undefined;
                    })
                    .onMount(FocusOwnWords()),
                ),
            ),
          helper === null
            ? null
            : h.div
                .attr("data-slot", "helper-wrapper")
                .class(INPUT_HELPER_WRAPPER)
                .children(helper),
        ),
    );
};

// ---------------------------------------------------------------------------
// Stages
// ---------------------------------------------------------------------------

const IntroOverlay = (h: OnboardingH, model: OnboardingModel) => {
  const exiting = model.introScene === "3" && model.introExiting;
  const sceneOneWords = ["Welcome", "to", "GAIA"] as const;
  const charOffsets: number[] = [];
  for (let index = 0; index < sceneOneWords.length; index++) {
    const previous = charOffsets[index - 1];
    charOffsets.push(
      index === 0
        ? 0
        : (previous ?? 0) + (sceneOneWords[index - 1]?.length ?? 0) + 1,
    );
  }

  const sceneTwoWords = "Your personal AI assistant".split(" ");

  return h.div
    .attr("aria-hidden", "true")
    .attr(
      "style",
      `opacity:${exiting ? "0" : "1"};filter:${exiting ? "blur(8px)" : "blur(0px)"};transition:opacity 900ms cubic-bezier(0.19,1,0.22,1),filter 900ms cubic-bezier(0.19,1,0.22,1)`,
    )
    .class(
      "pointer-events-none fixed inset-0 z-[60] flex items-center justify-center overflow-hidden bg-black",
    )
    .children(
      h.div
        .attr(
          "style",
          "background-image:url('/images/wallpapers/bands_gradient_black.png')",
        )
        .class("absolute inset-0 bg-center bg-cover"),
      h.div
        .attr(
          "style",
          "font-family:var(--font-aeonik), system-ui, sans-serif;font-weight:700;letter-spacing:-0.04em;line-height:1.05",
        )
        .class("relative z-10 px-8 text-center text-white")
        .children(
          model.introScene === "1"
            ? h.h1
                .attr("style", "font-size:clamp(48px, 9vw, 120px)")
                .class(
                  "m-0 flex flex-wrap items-center justify-center gap-x-[0.25em]",
                )
                .onMount(AnimateIntroScene({ kind: "char" }))
                .children(
                  sceneOneWords.map((word, wordIndex) =>
                    h.span.class("inline-flex whitespace-nowrap").children(
                      word.split("").map((char, charIndex) => {
                        const position =
                          (charOffsets[wordIndex] ?? 0) + charIndex;
                        return h.span
                          .key(`${wordIndex}-${charIndex}`)
                          .attr("data-intro-item", "char")
                          .attr("data-intro-index", String(position))
                          .class("inline-block")
                          .children(char);
                      }),
                    ),
                  ),
                )
            : null,
          model.introScene === "2"
            ? h.h1
                .attr(
                  "style",
                  "font-size:clamp(22px, 3.2vw, 44px);letter-spacing:-0.02em;font-weight:500",
                )
                .class(
                  "m-0 flex flex-wrap items-center justify-center gap-x-[0.28em]",
                )
                .onMount(AnimateIntroScene({ kind: "word" }))
                .children(
                  sceneTwoWords.map((word, index) =>
                    h.span
                      .key(`${index}`)
                      .attr("data-intro-item", "word")
                      .class("inline-block")
                      .children(word),
                  ),
                )
            : null,
        ),
    );
};

const Progress = (
  h: OnboardingH,
  model: OnboardingModel,
  stage: OnboardingStage,
) => {
  const currentStep = progressOf(model, stage);
  return h.nav
    .attr("aria-label", "Onboarding progress")
    .class(
      "fixed top-0 right-0 left-0 z-50 mx-auto flex max-w-3xl items-center justify-center gap-2 px-4 py-4",
    )
    .children(
      Array.from({ length: PROGRESS_TOTAL_STEPS }, (_, index) => index).map(
        (index) => {
          const isCompleted = index < currentStep;
          const isCurrent = index === currentStep;
          const fill = isCompleted || isCurrent ? 1 : 0;
          return h.div
            .key(`onboarding-progress-step-${index}`)
            .attr("role", "progressbar")
            .attr("aria-valuemin", "0")
            .attr("aria-valuemax", "100")
            .attr(
              "aria-valuenow",
              isCompleted ? "100" : isCurrent ? "100" : "0",
            )
            .attr("aria-label", `Step ${index + 1} of ${PROGRESS_TOTAL_STEPS}`)
            .class(
              "relative h-0.5 flex-1 overflow-hidden rounded-full bg-zinc-800",
            )
            .children(
              h.div
                .attr("style", `transform:scaleX(${fill})`)
                .class("absolute inset-0 origin-left rounded-full bg-primary"),
            );
        },
      ),
    );
};

const Replies = (h: OnboardingH, model: OnboardingModel) => {
  const question = QUESTIONS[model.questionIndex];
  if (question === undefined) return null;

  const profession = model.responses[FIELD_NAMES.PROFESSION];
  const draft = model.draftProfession;
  const isOther = draft !== null && !isListedProfession(draft);
  const customText = isOther && draft !== OTHER_PROFESSION ? (draft ?? "") : "";

  if (question.fieldName === FIELD_NAMES.PROFESSION) {
    return h.div().children(
      h.div
        .class("ml-auto flex w-full max-w-xl flex-col items-end gap-3 pt-3")
        .children(
          ChipRow(h, {
            label: "What do you do for work?",
            items: PROFESSION_OPTIONS,
            isSelected: (value) =>
              value === OTHER_PROFESSION ? isOther : value === draft,
            onSelect: (value) =>
              OnboardingMessage.SelectedProfession({ value }),
          }),
          isOther
            ? OwnWordsInput(h, {
                label: "Your job, in your words",
                placeholder: "What do you do?",
                maxLength: PROFESSION_MAX_LENGTH,
                value: customText,
                onChange: (value) =>
                  OnboardingMessage.SelectedProfession({
                    value: value.trim() === "" ? OTHER_PROFESSION : value,
                  }),
                onSubmit: () => OnboardingMessage.SubmittedProfession(),
              })
            : null,
          CtaButton(h, {
            label: "Continue",
            disabled: draft === null,
            onClick: () => OnboardingMessage.SubmittedProfession(),
          }),
        ),
    );
  }

  const selected = new Set(model.selectedNeeds);
  const picksLeft =
    NEEDS_MAX_SELECTION -
    model.selectedNeeds.length -
    (model.otherNeedOpen ? 1 : 0);
  const rolePhrase =
    profession === undefined ? undefined : ROLE_PHRASES[profession];
  const note = (value: string) =>
    rolePhrase !== undefined && isRoleNeed(value)
      ? `Personalised for you, since you're ${rolePhrase}`
      : null;

  return h.div().children(
    h.div
      .class("ml-auto flex w-full max-w-xl flex-col items-end gap-3 pt-3")
      .children(
        ChipRow(h, {
          label: "What do you want off your plate first?",
          items: [...needOptionsFor(profession ?? null), OTHER_NEED_OPTION],
          isSelected: (value) =>
            value === OTHER_NEED ? model.otherNeedOpen : selected.has(value),
          isDisabled: () => isAtNeedsCap(model),
          note,
          onSelect: (value) =>
            value === OTHER_NEED
              ? OnboardingMessage.ToggledOtherNeed()
              : OnboardingMessage.ToggledNeed({ value }),
        }),
        h.p
          .class(
            `w-full text-right text-xs ${
              picksLeft > 0 ? "text-zinc-300" : "text-zinc-500"
            }`,
          )
          .children(needsHint(picksLeft)),
        model.otherNeedOpen
          ? OwnWordsInput(h, {
              label: "Something else, in your words",
              placeholder: "What else should I take over?",
              maxLength: OTHER_NEED_MAX_LENGTH,
              value: model.otherNeed,
              onChange: (value) =>
                OnboardingMessage.ChangedOtherNeed({ value }),
              onSubmit: () => OnboardingMessage.SubmittedNeeds(),
            })
          : null,
        CtaButton(h, {
          label: "Continue",
          disabled: !canSubmitNeeds(model),
          onClick: () => OnboardingMessage.SubmittedNeeds(),
        }),
      ),
  );
};

const QuestionsStage = (h: OnboardingH, model: OnboardingModel) => {
  const firstName = firstNameOf(model.name, model.email);
  const messages = transcriptOf(model, firstName);
  return h.div().children(
    messages.map((message) => MessageBlock(h, message)),
    Replies(h, model),
  );
};

const PlatformStage = (h: OnboardingH, _model: OnboardingModel) =>
  h.div().children(
    h.div.class("mt-4 flex flex-col gap-3").children(
      BotBubble(h, PLATFORM_INTRO_LINES),
      h.div.children(
        h.div.class("flex flex-col items-start gap-2 sm:ml-10.75").children(
          h.div.class("flex flex-wrap gap-2").children(
            HOSTED_PLATFORMS.map((platform) =>
              h.div.key(platform).children(
                h.button
                  .attr(
                    "style",
                    "background:linear-gradient(to bottom, #444, #000);border-color:#111113;color:#ffffff;box-shadow:none",
                  )
                  .class(PLATFORM_BUTTON_CLASS)
                  .on("click", () => {
                    // iMessage registers a number in React's modal, which this
                    // port does not draw; skipping is the honest advance.
                    if (platform === "imessage") {
                      return OnboardingMessage.SkippedPlatforms();
                    }
                    if (typeof window !== "undefined") {
                      window.open(
                        PLATFORM_LINKS[platform],
                        "_blank",
                        "noopener,noreferrer",
                      );
                    }
                    return OnboardingMessage.ConnectedPlatform({ platform });
                  })
                  .children(
                    h.img
                      .attr("src", PLATFORM_ICONS[platform])
                      .attr("alt", PLATFORM_LABELS[platform])
                      .attr("width", "100")
                      .attr("height", "100")
                      .class("size-6 max-h-6 max-w-6"),
                    PLATFORM_LABELS[platform],
                  ),
              ),
            ),
          ),
          h.div.class("flex flex-col items-start gap-1").children(
            h.button
              .class(BUTTON_FLAT_MD)
              .on("click", () => OnboardingMessage.SkippedPlatforms())
              .children("Skip"),
            h.p
              .class(
                "flex flex-wrap items-center gap-1 px-1 text-xs text-zinc-400",
              )
              .children(
                "Don't worry, you can connect more platforms like ",
                h.span
                  .class("inline-flex items-center gap-1 text-zinc-300")
                  .children(
                    h.img
                      .attr("src", "/images/icons/macos/slack.webp")
                      .attr("alt", "")
                      .attr("width", "100")
                      .attr("height", "100")
                      .class("size-3.5"),
                    "Slack",
                  ),
                " and ",
                h.span
                  .class("inline-flex items-center gap-1 text-zinc-300")
                  .children(
                    h.img
                      .attr("src", "/images/icons/macos/discord.webp")
                      .attr("alt", "")
                      .attr("width", "100")
                      .attr("height", "100")
                      .class("size-3.5"),
                    "Discord",
                  ),
                " later.",
              ),
          ),
        ),
      ),
    ),
  );

const ChatStage = (h: OnboardingH, model: OnboardingModel) => {
  const failed = model.submissionError !== null;
  return h.div().children(
    h.div.class("mt-4 flex flex-col gap-3").children(
      BotBubble(h, [failed ? FINISH_FAILED_MESSAGE : FINISHING_MESSAGE]),
      failed || !model.submitting
        ? null
        : h.div
            .attr("aria-label", "Finishing setup")
            .class(
              "relative inline-flex flex-col gap-2 items-center justify-center sm:ml-10.75",
            )
            .children(
              h.div
                .class("relative flex translate-y-2/4 w-5 h-5")
                .children(
                  [0, 1, 2].map((index) =>
                    h.i
                      .key(`dot-${index}`)
                      .attr("style", `--dot-index:${index}`)
                      .class(
                        "relative rounded-full mx-auto size-1 bg-default animate-blink spinner-dot-blink-animation",
                      ),
                  ),
                ),
            ),
    ),
  );
};

const devSkip = (h: OnboardingH, model: OnboardingModel) => {
  if (process.env.NODE_ENV !== "development") return null;
  const running = model.devSkipping;
  return h.div.class("fixed bottom-4 left-4 z-50").children(
    h.button
      .disabled(running)
      .class(
        `${BUTTON_FLAT_WARNING_SM}${running ? " opacity-disabled pointer-events-none" : ""}`,
      )
      .on("click", () => OnboardingMessage.PressedDevSkip())
      .children("Skip onboarding (dev only)"),
  );
};

const Composer = (
  h: OnboardingH,
  model: OnboardingModel,
  stage: OnboardingStage,
) => {
  if (stage !== "chat" || model.submitting) return null;
  return h.div.class("flex justify-center pb-16 sm:pb-6").children(
    CtaButton(h, {
      label:
        model.submissionError === null ? FINISH_CTA_LABEL : FINISH_RETRY_LABEL,
      onClick: () => OnboardingMessage.SubmittedOnboarding(),
    }),
  );
};

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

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

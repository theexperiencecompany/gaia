import type { Option, Question } from "./onboarding.types";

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

export const ROLE_PHRASES: Readonly<Record<string, string>> = {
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

export const isRoleNeed = (value: string): boolean =>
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
export const HOSTED_PLATFORMS = ["telegram", "whatsapp", "imessage"] as const;

type BotPlatform = (typeof HOSTED_PLATFORMS)[number];

export const PLATFORM_LABELS: Readonly<Record<BotPlatform, string>> = {
  telegram: "Telegram",
  whatsapp: "WhatsApp",
  imessage: "iMessage",
};

export const PLATFORM_ICONS: Readonly<Record<BotPlatform, string>> = {
  telegram: "/images/icons/macos/telegram.webp",
  whatsapp: "/images/icons/macos/whatsapp.webp",
  imessage: "/images/icons/macos/imessage.webp",
};

/** `BOT_LINKS` from `features/bots/constants.ts`, for host's bots. */
export const PLATFORM_LINKS: Readonly<Record<BotPlatform, string>> = {
  telegram: "https://t.me/heygaia_bot",
  whatsapp: "https://wa.me/12762088737",
  imessage: "/settings/linked-accounts",
};

export const PROGRESS_TOTAL_STEPS = 5;

export const messageBreakToken = "<NEW_MESSAGE_BREAK>";

/** `remark-smartypants` turns apostrophes into the typographic mark. */
export const typographic = (text: string): string =>
  text.replace(/'/g, "\u2019");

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

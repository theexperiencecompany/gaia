/**
 * Curated task prompts for the new-chat empty state, tagged by profession
 * archetype (five buckets over the ten onboarding professions). Shared by web
 * and mobile so both show the same prompts, labels and selection rules.
 *
 * Every prompt is written the way the USER would say it — it lands in the
 * composer verbatim on tap.
 */

export type ProfessionArchetype =
  | "builder"
  | "operator"
  | "founder"
  | "scholar"
  | "default";

export type StarterPromptIcon =
  | "brain"
  | "alert"
  | "book"
  | "calendar"
  | "chart"
  | "clock"
  | "github"
  | "globe"
  | "help"
  | "mail"
  | "note"
  | "pencil"
  | "quill"
  | "rocket"
  | "search"
  | "sparkles"
  | "task"
  | "zap";

export interface StarterPrompt {
  prompt: string;
  icon: StarterPromptIcon;
  /** Undefined = shown to every archetype. */
  archetypes?: ProfessionArchetype[];
  /** Delivers value with zero integrations connected. */
  zeroSetup: boolean;
}

const PROFESSION_ARCHETYPES: Record<string, ProfessionArchetype> = {
  engineering: "builder",
  product: "builder",
  executive: "operator",
  sales: "operator",
  marketing: "operator",
  finance: "operator",
  founder: "founder",
  student: "scholar",
  creative: "default",
  other: "default",
};

function getArchetype(profession: string | undefined): ProfessionArchetype {
  return (
    (profession && PROFESSION_ARCHETYPES[profession.toLowerCase()]) || "default"
  );
}

const STARTER_PROMPT_COUNT = 3;

const STARTER_PROMPTS: StarterPrompt[] = [
  // Universal — zero setup
  {
    prompt: "What can you actually do for me?",
    icon: "sparkles",
    zeroSetup: true,
  },
  { prompt: "Help me plan my day", icon: "task", zeroSetup: true },
  {
    prompt: "Set a goal and keep me on track",
    icon: "rocket",
    zeroSetup: true,
  },
  {
    prompt: "Remind me to drink water every 2 hours",
    icon: "clock",
    zeroSetup: true,
  },
  {
    prompt: "Give me a quick briefing on today's news",
    icon: "globe",
    zeroSetup: true,
  },
  {
    prompt: "Turn my messy notes into a todo list",
    icon: "note",
    zeroSetup: true,
  },
  {
    prompt: "Research something I've been putting off",
    icon: "search",
    zeroSetup: true,
  },
  {
    prompt: "Help me write a message I keep avoiding",
    icon: "quill",
    zeroSetup: true,
  },

  // Universal — needs an integration (a tap becomes a connect funnel)
  { prompt: "Triage my inbox for today", icon: "mail", zeroSetup: false },
  { prompt: "Summarize my unread emails", icon: "mail", zeroSetup: false },
  {
    prompt: "What's on my calendar this week?",
    icon: "calendar",
    zeroSetup: false,
  },
  {
    prompt: "Find me a free hour tomorrow",
    icon: "calendar",
    zeroSetup: false,
  },
  {
    prompt: "Draft replies to emails waiting on me",
    icon: "pencil",
    zeroSetup: false,
  },

  // Builder
  {
    prompt: "Summarize my open pull requests",
    icon: "github",
    archetypes: ["builder"],
    zeroSetup: false,
  },
  {
    prompt: "Draft my standup update",
    icon: "pencil",
    archetypes: ["builder"],
    zeroSetup: true,
  },
  {
    prompt: "Help me think through a technical decision",
    icon: "brain",
    archetypes: ["builder"],
    zeroSetup: true,
  },
  {
    prompt: "Turn this week's work into release notes",
    icon: "note",
    archetypes: ["builder"],
    zeroSetup: true,
  },

  // Operator
  {
    prompt: "Draft my weekly status update",
    icon: "pencil",
    archetypes: ["operator"],
    zeroSetup: true,
  },
  {
    prompt: "Prep me for tomorrow's meetings",
    icon: "calendar",
    archetypes: ["operator"],
    zeroSetup: false,
  },
  {
    prompt: "Turn my meeting notes into action items",
    icon: "task",
    archetypes: ["operator"],
    zeroSetup: true,
  },
  {
    prompt: "What's slipping that needs my attention?",
    icon: "alert",
    archetypes: ["operator"],
    zeroSetup: false,
  },

  // Founder
  {
    prompt: "Draft this month's investor update",
    icon: "chart",
    archetypes: ["founder"],
    zeroSetup: true,
  },
  {
    prompt: "Research my competitors for me",
    icon: "search",
    archetypes: ["founder"],
    zeroSetup: true,
  },
  {
    prompt: "Prioritize what needs me today",
    icon: "zap",
    archetypes: ["founder"],
    zeroSetup: true,
  },
  {
    prompt: "Draft a follow-up for yesterday's call",
    icon: "quill",
    archetypes: ["founder"],
    zeroSetup: false,
  },

  // Scholar
  {
    prompt: "Build me a study plan for this week",
    icon: "book",
    archetypes: ["scholar"],
    zeroSetup: true,
  },
  {
    prompt: "Summarize a paper or article for me",
    icon: "note",
    archetypes: ["scholar"],
    zeroSetup: true,
  },
  {
    prompt: "Flag my upcoming deadlines",
    icon: "clock",
    archetypes: ["scholar"],
    zeroSetup: false,
  },
  {
    prompt: "Quiz me on what I'm studying",
    icon: "help",
    archetypes: ["scholar"],
    zeroSetup: true,
  },
];

const shuffleArray = <T>(array: T[]): T[] => {
  const shuffled = [...array];
  for (let i = shuffled.length - 1; i > 0; i--) {
    // Cosmetic shuffle of starter-prompt suggestions — no security property.
    const j = Math.floor(Math.random() * (i + 1));
    [shuffled[i], shuffled[j]] = [shuffled[j], shuffled[i]];
  }
  return shuffled;
};

/** Asks for one job done now, not a tour: "what can you do" drew feature lists. */
export const FIRST_JOB_PROMPT =
  "What's one thing you can take care of for me today? Start on it.";

/** Every starter prompt for a user's profession: the three to open on, then the rest shuffled. */
export function shuffleStarterPrompts(
  profession: string | null | undefined,
): StarterPrompt[] {
  const archetype = getArchetype(profession ?? undefined);
  const eligible = STARTER_PROMPTS.filter(
    (p) => !p.archetypes || p.archetypes.includes(archetype),
  );

  const personaPool = shuffleArray(eligible.filter((p) => p.archetypes));
  const universalPool = shuffleArray(eligible.filter((p) => !p.archetypes));

  // One persona-specific prompt when the archetype has any, rest universal.
  const picked = [
    ...personaPool.slice(0, 1),
    ...universalPool,
    ...personaPool.slice(1),
  ].slice(0, STARTER_PROMPT_COUNT);

  // Guarantee one zero-setup anchor so there's always an instant-value tap.
  if (!picked.some((p) => p.zeroSetup)) {
    const alreadyPicked = new Set(picked);
    const anchor = shuffleArray(
      eligible.filter((p) => p.zeroSetup && !alreadyPicked.has(p)),
    )[0];
    if (anchor) picked[picked.length - 1] = anchor;
  }

  const opening = new Set(picked);
  const rest = eligible.filter((prompt) => !opening.has(prompt));
  return [...shuffleArray(picked), ...shuffleArray(rest)];
}

/** Pick the three new-chat starter prompts for a user's profession. */
export const pickStarterPrompts = (
  profession: string | null | undefined,
): StarterPrompt[] =>
  shuffleStarterPrompts(profession).slice(0, STARTER_PROMPT_COUNT);

/**
 * The curated new-chat prompts, copied 1:1 from
 * apps/web/src/features/chat/components/interface/sections/starterPrompts.ts.
 * `icon` is a key into `GLYPHS` instead of a React component.
 *
 * Selection guarantees at least one archetype-specific prompt when the pool
 * has one, and at least one zero-setup prompt so a fresh account with no
 * integrations always has a tap that pays off immediately.
 */

type ProfessionArchetype =
  | "builder"
  | "operator"
  | "founder"
  | "scholar"
  | "default";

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

export interface StarterPrompt {
  readonly prompt: string;
  readonly icon: string;
  /** Undefined = shown to every archetype. */
  readonly archetypes?: readonly ProfessionArchetype[];
  /** Delivers value with zero integrations connected. */
  readonly zeroSetup: boolean;
}

const STARTER_PROMPT_COUNT = 3;

const STARTER_PROMPTS: readonly StarterPrompt[] = [
  // Universal — zero setup
  {
    prompt: "What can you actually do for me?",
    icon: "Sparkles",
    zeroSetup: true,
  },
  { prompt: "Help me plan my day", icon: "TaskAdd", zeroSetup: true },
  {
    prompt: "Set a goal and keep me on track",
    icon: "Rocket01",
    zeroSetup: true,
  },
  {
    prompt: "Remind me to drink water every 2 hours",
    icon: "Clock01",
    zeroSetup: true,
  },
  {
    prompt: "Give me a quick briefing on today's news",
    icon: "Global",
    zeroSetup: true,
  },
  {
    prompt: "Turn my messy notes into a todo list",
    icon: "Note01",
    zeroSetup: true,
  },
  {
    prompt: "Research something I've been putting off",
    icon: "Search",
    zeroSetup: true,
  },
  {
    prompt: "Help me write a message I keep avoiding",
    icon: "QuillWrite01",
    zeroSetup: true,
  },

  // Universal — needs an integration (a tap becomes a connect funnel)
  { prompt: "Triage my inbox for today", icon: "Mail01", zeroSetup: false },
  { prompt: "Summarize my unread emails", icon: "Mail01", zeroSetup: false },
  {
    prompt: "What's on my calendar this week?",
    icon: "Calendar",
    zeroSetup: false,
  },
  {
    prompt: "Find me a free hour tomorrow",
    icon: "Calendar",
    zeroSetup: false,
  },
  {
    prompt: "Draft replies to emails waiting on me",
    icon: "PencilEdit01",
    zeroSetup: false,
  },

  // Builder
  {
    prompt: "Summarize my open pull requests",
    icon: "Github01",
    archetypes: ["builder"],
    zeroSetup: false,
  },
  {
    prompt: "Draft my standup update",
    icon: "PencilEdit01",
    archetypes: ["builder"],
    zeroSetup: true,
  },
  {
    prompt: "Help me think through a technical decision",
    icon: "AiBrain01",
    archetypes: ["builder"],
    zeroSetup: true,
  },
  {
    prompt: "Turn this week's work into release notes",
    icon: "Note01",
    archetypes: ["builder"],
    zeroSetup: true,
  },

  // Operator
  {
    prompt: "Draft my weekly status update",
    icon: "PencilEdit01",
    archetypes: ["operator"],
    zeroSetup: true,
  },
  {
    prompt: "Prep me for tomorrow's meetings",
    icon: "Calendar",
    archetypes: ["operator"],
    zeroSetup: false,
  },
  {
    prompt: "Turn my meeting notes into action items",
    icon: "TaskAdd",
    archetypes: ["operator"],
    zeroSetup: true,
  },
  {
    prompt: "What's slipping that needs my attention?",
    icon: "AlertCircle",
    archetypes: ["operator"],
    zeroSetup: false,
  },

  // Founder
  {
    prompt: "Draft this month's investor update",
    icon: "ChartIncrease",
    archetypes: ["founder"],
    zeroSetup: true,
  },
  {
    prompt: "Research my competitors for me",
    icon: "Search",
    archetypes: ["founder"],
    zeroSetup: true,
  },
  {
    prompt: "Prioritize what needs me today",
    icon: "Zap",
    archetypes: ["founder"],
    zeroSetup: true,
  },
  {
    prompt: "Draft a follow-up for yesterday's call",
    icon: "QuillWrite01",
    archetypes: ["founder"],
    zeroSetup: false,
  },

  // Scholar
  {
    prompt: "Build me a study plan for this week",
    icon: "BookOpen01",
    archetypes: ["scholar"],
    zeroSetup: true,
  },
  {
    prompt: "Summarize a paper or article for me",
    icon: "Note01",
    archetypes: ["scholar"],
    zeroSetup: true,
  },
  {
    prompt: "Flag my upcoming deadlines",
    icon: "Clock01",
    archetypes: ["scholar"],
    zeroSetup: false,
  },
  {
    prompt: "Quiz me on what I'm studying",
    icon: "HelpCircle",
    archetypes: ["scholar"],
    zeroSetup: true,
  },
];

const shuffleArray = <T>(array: readonly T[], random: () => number): T[] => {
  const shuffled = [...array];
  for (let i = shuffled.length - 1; i > 0; i--) {
    // Cosmetic shuffle of starter-prompt suggestions; no security property
    // depends on this randomness.
    const j = Math.floor(random() * (i + 1));
    const current = shuffled[i] as T;
    shuffled[i] = shuffled[j] as T;
    shuffled[j] = current;
  }
  return shuffled;
};

export function pickStarterPrompts(
  profession: string | null | undefined,
  random: () => number = Math.random,
): StarterPrompt[] {
  const archetype = getArchetype(profession ?? undefined);
  const eligible = STARTER_PROMPTS.filter(
    (p) => !p.archetypes || p.archetypes.includes(archetype),
  );

  const personaPool = shuffleArray(
    eligible.filter((p) => p.archetypes),
    random,
  );
  const universalPool = shuffleArray(
    eligible.filter((p) => !p.archetypes),
    random,
  );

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
      random,
    )[0];
    if (anchor) picked[picked.length - 1] = anchor;
  }

  return shuffleArray(picked, random);
}

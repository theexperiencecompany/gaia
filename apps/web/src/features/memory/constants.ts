import type { MemoryImportSource } from "@shared/api/generated";
import type { GraphThemeColors } from "@supermemory/memory-graph";

export const MAX_MEMORY_LENGTH = 500;

export const JOURNAL_RANGE_DAYS = 14;

export const IMPORT_POLL_MS = 2_000;

/** What the user asks ChatGPT or Claude, so its answer can be pasted into GAIA. */
export const MEMORY_EXPORT_PROMPT = `I'm setting up another assistant and want it to know me as well as you do. List everything you remember about me: your saved memories, my custom instructions, and what you've learned from our past chats.

Cover:
- Who I am: name, age, where I live, languages
- The people in my life, how we're related, and dates like birthdays
- Work or studies: role, company, projects, goals, tools I use
- What I like and don't: food, travel, brands, hobbies
- Health, routines and habits
- How I want answers written, and anything I told you to always or never do

Write one fact per line. Keep the real names, numbers and dates, and my own words for instructions. Don't summarise, don't skip small things, and don't guess: only what you really know. Leave out passwords and other secrets. Reply with only the list, in one code block.`;

/** The assistants a list can be fetched from in one press: each opens a new chat with the prompt typed in. */
export const IMPORT_ASSISTANTS = [
  {
    source: "chatgpt",
    name: "ChatGPT",
    icon: "/images/icons/chatgpt.webp",
    href: `https://chatgpt.com/?q=${encodeURIComponent(MEMORY_EXPORT_PROMPT)}`,
  },
  {
    source: "claude",
    name: "Claude",
    icon: "/images/brands/claude.webp",
    href: `https://claude.ai/new?q=${encodeURIComponent(MEMORY_EXPORT_PROMPT)}`,
  },
] as const satisfies readonly {
  source: MemoryImportSource;
  name: string;
  icon: string;
  href: string;
}[];

/** The colour role each part of the memory graph takes; it draws on a canvas, so MemoryGraphView resolves them. */
export const MEMORY_GRAPH_ROLES = {
  bg: "page",
  docFill: "card",
  docStroke: "line-strong",
  docInnerFill: "inset",
  memFill: "control",
  memFillHover: "control-hover",
  memStrokeDefault: "control-hover",
  accent: "accent",
  textPrimary: "ink-strong",
  textSecondary: "ink-muted",
  textMuted: "ink-faint",
  edgeDerives: "line-strong",
  edgeUpdates: "accent",
  edgeExtends: "ink-faint",
  memBorderForgotten: "danger",
  memBorderExpiring: "warning",
  memBorderRecent: "accent",
  glowColor: "accent",
  iconColor: "ink-muted",
  popoverBg: "panel",
  popoverBorder: "line",
  popoverTextPrimary: "ink-strong",
  popoverTextSecondary: "ink-muted",
  popoverTextMuted: "ink-faint",
  controlBg: "panel",
  controlBorder: "line",
} as const satisfies Partial<Record<keyof GraphThemeColors, string>>;

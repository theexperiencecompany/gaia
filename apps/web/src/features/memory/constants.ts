import type { MemoryDocType } from "@shared/api/generated";
import type { GraphThemeColors } from "@supermemory/memory-graph";
import { LIGHT_PALETTE } from "@/config/theme/palette";
import type { Theme } from "@/lib/theme/theme";

export const MEMORY_PAGE_SIZE = 20;

export const MAX_MEMORY_LENGTH = 500;

export const JOURNAL_RANGE_DAYS = 14;

export const CORE_DOCUMENTS: {
  docType: MemoryDocType;
  fileName: string;
  description: string;
}[] = [
  {
    docType: "user_md",
    fileName: "user.md",
    description: "Who you are: identity, work, places, and routines",
  },
  {
    docType: "memory_md",
    fileName: "memory.md",
    description: "How GAIA assists you: tone, conventions, and preferences",
  },
  {
    docType: "agenda_md",
    fileName: "agenda.md",
    description: "Open loops: active projects, commitments, and deadlines",
  },
  {
    docType: "people_md",
    fileName: "people.md",
    description: "People in your life: names, roles, and key dates",
  },
];

const { surfaces, ink, lines } = LIGHT_PALETTE;

/** The memory graph draws on a canvas, which cannot read CSS variables, so it takes GAIA's colours by theme. */
export const MEMORY_GRAPH_THEMES: Record<Theme, Partial<GraphThemeColors>> = {
  dark: {
    bg: "#111111",
    docFill: "#27272a",
    docStroke: "#3f3f46",
    docInnerFill: "#18181b",
    memFill: "#3f3f46",
    memFillHover: "#52525b",
    memStrokeDefault: "#52525b",
    accent: "#00bbff",
    textPrimary: "#fafafa",
    textSecondary: "#a1a1aa",
    textMuted: "#71717a",
    edgeDerives: "#3f3f46",
    edgeUpdates: "#00bbff",
    edgeExtends: "#71717a",
    memBorderForgotten: "#f87171",
    memBorderExpiring: "#f5a524",
    memBorderRecent: "#00bbff",
    glowColor: "#00bbff",
    iconColor: "#a1a1aa",
    popoverBg: "#18181b",
    popoverBorder: "#27272a",
    popoverTextPrimary: "#fafafa",
    popoverTextSecondary: "#a1a1aa",
    popoverTextMuted: "#71717a",
    controlBg: "#18181b",
    controlBorder: "#27272a",
  },
  light: {
    bg: surfaces["primary-bg"],
    docFill: surfaces["zinc-800"],
    docStroke: lines["zinc-600"],
    docInnerFill: surfaces["zinc-900"],
    memFill: surfaces["zinc-700"],
    memFillHover: surfaces["zinc-600"],
    memStrokeDefault: lines["zinc-500"],
    accent: "#00bbff",
    textPrimary: ink["zinc-50"],
    textSecondary: ink["zinc-400"],
    textMuted: ink["zinc-500"],
    edgeDerives: lines["zinc-600"],
    edgeUpdates: "#00bbff",
    edgeExtends: lines["zinc-500"],
    memBorderForgotten: ink.danger,
    memBorderExpiring: "#f5a524",
    memBorderRecent: "#00bbff",
    glowColor: "#00bbff",
    iconColor: ink["zinc-400"],
    popoverBg: surfaces["zinc-900"],
    popoverBorder: lines["zinc-800"],
    popoverTextPrimary: ink["zinc-50"],
    popoverTextSecondary: ink["zinc-400"],
    popoverTextMuted: ink["zinc-500"],
    controlBg: surfaces["zinc-900"],
    controlBorder: lines["zinc-800"],
  },
};

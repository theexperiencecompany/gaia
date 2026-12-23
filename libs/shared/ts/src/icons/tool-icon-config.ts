/**
 * Tool Icon Configuration - Shared Source of Truth
 *
 * React-free config used by web (Next.js), mobile (React Native), and Edge
 * runtime (OG image generation). Each platform handles icon rendering itself.
 *
 * For image-based icons: `icon` is a key name (e.g. "gmail") — platforms
 * resolve the actual URL or asset from it.
 * For component-based icons: `icon` is the gaia-icons component name.
 */

export interface ToolIconConfig {
  /** Gaia icon component name, or key name for image-based icons */
  icon: string;
  /** Tailwind background color class */
  bgColor: string;
  /** Tailwind text color class */
  iconColor: string;
  /** Raw background color for React Native and OG images */
  bgColorRaw: string;
  /** Raw icon color for React Native and OG images */
  iconColorRaw: string;
  /** Whether this uses an image vs a gaia-icons component */
  isImage: boolean;
}

export function normalizeCategoryName(name: string): string {
  if (!name) return "general";
  return name
    .toLowerCase()
    .trim()
    .replace(/[\s-]+/g, "_")
    .replace(/_+/g, "_")
    .replace(/(?:^_|_$)/g, "");
}

export const iconAliases: Record<string, string> = {
  calendar: "googlecalendar",
  google_calendar: "googlecalendar",
  planner: "plan_tasks",
  gaia_knowledge_guide: "gaia",
};

export const toolIconConfigs: Record<string, ToolIconConfig> = {
  // Image-based integrations
  gmail: {
    icon: "gmail",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  googledocs: {
    icon: "googledocs",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  googledrive: {
    icon: "googledrive",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  googlesheets: {
    icon: "googlesheets",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  search: {
    icon: "search",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  weather: {
    icon: "weather",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  notion: {
    icon: "notion",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  twitter: {
    icon: "twitter",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  linkedin: {
    icon: "linkedin",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  googlecalendar: {
    icon: "googlecalendar",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  github: {
    icon: "github",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  reddit: {
    icon: "reddit",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  airtable: {
    icon: "airtable",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  linear: {
    icon: "linear",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  slack: {
    icon: "slack",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  hubspot: {
    icon: "hubspot",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  googletasks: {
    icon: "googletasks",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  todoist: {
    icon: "todoist",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  microsoft_teams: {
    icon: "microsoft_teams",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  googlemeet: {
    icon: "googlemeet",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  zoom: {
    icon: "zoom",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  google_maps: {
    icon: "google_maps",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  asana: {
    icon: "asana",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  trello: {
    icon: "trello",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  instagram: {
    icon: "instagram",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  clickup: {
    icon: "clickup",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  deepwiki: {
    icon: "deepwiki",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  context7: {
    icon: "context7",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  hackernews: {
    icon: "hackernews",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  instacart: {
    icon: "instacart",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  yelp: {
    icon: "yelp",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  vercel: {
    icon: "vercel",
    bgColor: "bg-card",
    iconColor: "text-ink-strong",
    bgColorRaw: "#27272a",
    iconColorRaw: "#ffffff",
    isImage: true,
  },
  perplexity: {
    icon: "perplexity",
    bgColor: "bg-card",
    iconColor: "text-ink-strong",
    bgColorRaw: "#27272a",
    iconColorRaw: "#ffffff",
    isImage: true,
  },
  figma: {
    icon: "figma",
    bgColor: "bg-card",
    iconColor: "text-ink-strong",
    bgColorRaw: "#27272a",
    iconColorRaw: "#ffffff",
    isImage: true,
  },
  posthog: {
    icon: "posthog",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  agentmail: {
    icon: "agentmail",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  calcom: {
    icon: "calcom",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  calendly: {
    icon: "calendly",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  outlook: {
    icon: "outlook",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  jira: {
    icon: "jira",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  dropbox: {
    icon: "dropbox",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },
  gaia: {
    icon: "gaia",
    bgColor: "bg-accent-soft",
    iconColor: "text-ink",
    bgColorRaw: "#00bbff26",
    iconColorRaw: "#e4e4e7",
    isImage: true,
  },

  // Category icons — use gaia-icons component names
  todos: {
    icon: "CheckListIcon",
    bgColor: "bg-tag-green-soft backdrop-blur",
    iconColor: "text-tag-green",
    bgColorRaw: "rgba(16, 185, 129, 0.2)",
    iconColorRaw: "#34d399",
    isImage: false,
  },
  reminders: {
    icon: "AlarmClockIcon",
    bgColor: "bg-tag-blue-soft backdrop-blur",
    iconColor: "text-tag-blue",
    bgColorRaw: "rgba(59, 130, 246, 0.2)",
    iconColorRaw: "#60a5fa",
    isImage: false,
  },
  manual: {
    icon: "BookOpen01Icon",
    bgColor: "bg-tag-yellow-soft backdrop-blur",
    iconColor: "text-tag-yellow",
    bgColorRaw: "rgba(245, 158, 11, 0.2)",
    iconColorRaw: "#fbbf24",
    isImage: false,
  },
  documents: {
    icon: "FileEmpty02Icon",
    bgColor: "bg-tag-orange-soft backdrop-blur",
    iconColor: "text-reddit",
    bgColorRaw: "rgba(249, 115, 22, 0.2)",
    iconColorRaw: "#fb923c",
    isImage: false,
  },
  development: {
    icon: "SourceCodeCircleIcon",
    bgColor: "bg-tag-cyan-soft backdrop-blur",
    iconColor: "text-tag-cyan",
    bgColorRaw: "rgba(6, 182, 212, 0.2)",
    iconColorRaw: "#22d3ee",
    isImage: false,
  },
  memory: {
    icon: "Brain02Icon",
    bgColor: "bg-tag-indigo-soft backdrop-blur",
    iconColor: "text-tag-indigo",
    bgColorRaw: "rgba(99, 102, 241, 0.2)",
    iconColorRaw: "#818cf8",
    isImage: false,
  },
  creative: {
    icon: "Image02Icon",
    bgColor: "bg-tag-pink-soft backdrop-blur",
    iconColor: "text-tag-pink",
    bgColorRaw: "rgba(236, 72, 153, 0.2)",
    iconColorRaw: "#f472b6",
    isImage: false,
  },
  notifications: {
    icon: "NotificationIcon",
    bgColor: "bg-tag-yellow-soft backdrop-blur",
    iconColor: "text-tag-yellow",
    bgColorRaw: "rgba(234, 179, 8, 0.2)",
    iconColorRaw: "#facc15",
    isImage: false,
  },
  webpage: {
    icon: "InformationCircleIcon",
    bgColor: "bg-tag-violet-soft backdrop-blur",
    iconColor: "text-tag-violet",
    bgColorRaw: "rgba(168, 85, 247, 0.2)",
    iconColorRaw: "#c084fc",
    isImage: false,
  },
  browser: {
    icon: "AiWebBrowsingIcon",
    bgColor: "bg-accent-soft backdrop-blur",
    iconColor: "text-accent",
    bgColorRaw: "rgba(0, 187, 255, 0.2)",
    iconColorRaw: "#00bbff",
    isImage: false,
  },
  support: {
    icon: "InformationCircleIcon",
    bgColor: "bg-tag-blue-soft backdrop-blur",
    iconColor: "text-tag-blue",
    bgColorRaw: "rgba(59, 130, 246, 0.2)",
    iconColorRaw: "#60a5fa",
    isImage: false,
  },
  account: {
    icon: "UserAccountIcon",
    bgColor: "bg-tag-blue-soft backdrop-blur",
    iconColor: "text-tag-blue",
    bgColorRaw: "rgba(14, 165, 233, 0.2)",
    iconColorRaw: "#38bdf8",
    isImage: false,
  },
  billing: {
    icon: "CreditCardIcon",
    bgColor: "bg-tag-green-soft backdrop-blur",
    iconColor: "text-tag-green",
    bgColorRaw: "rgba(34, 197, 94, 0.2)",
    iconColorRaw: "#4ade80",
    isImage: false,
  },
  general: {
    icon: "ToolsIcon",
    bgColor: "bg-ink-faint backdrop-blur",
    iconColor: "text-ink-muted",
    bgColorRaw: "rgba(113, 113, 122, 0.2)",
    iconColorRaw: "#a1a1aa",
    isImage: false,
  },
  integrations: {
    icon: "ConnectIcon",
    bgColor: "bg-control",
    iconColor: "text-ink",
    bgColorRaw: "#3f3f46",
    iconColorRaw: "#e4e4e7",
    isImage: false,
  },
  handoff: {
    icon: "SquareArrowUpRight02Icon",
    bgColor: "bg-tag-blue-soft backdrop-blur",
    iconColor: "text-tag-blue",
    bgColorRaw: "rgba(14, 165, 233, 0.2)",
    iconColorRaw: "#38bdf8",
    isImage: false,
  },
  spawn_subagent: {
    icon: "WorkflowCircle06Icon",
    bgColor: "bg-tag-violet-soft backdrop-blur",
    iconColor: "text-tag-violet",
    bgColorRaw: "rgba(139, 92, 246, 0.2)",
    iconColorRaw: "#a78bfa",
    isImage: false,
  },
  retrieve_tools: {
    icon: "PackageOpenIcon",
    bgColor: "bg-tag-indigo-soft backdrop-blur",
    iconColor: "text-tag-indigo",
    bgColorRaw: "rgba(99, 102, 241, 0.2)",
    iconColorRaw: "#818cf8",
    isImage: false,
  },
  executor: {
    icon: "ComputerTerminal01Icon",
    bgColor: "bg-tag-teal-soft backdrop-blur",
    iconColor: "text-tag-teal",
    bgColorRaw: "rgba(20, 184, 166, 0.2)",
    iconColorRaw: "#2dd4bf",
    isImage: false,
  },
  cancel_executor: {
    icon: "CancelCircleHalfDotIcon",
    bgColor: "bg-tag-red-soft backdrop-blur",
    iconColor: "text-tag-red",
    bgColorRaw: "rgba(239, 68, 68, 0.2)",
    iconColorRaw: "#f87171",
    isImage: false,
  },
  filesystem: {
    icon: "FolderFileStorageIcon",
    bgColor: "bg-tag-fuchsia-soft backdrop-blur",
    iconColor: "text-tag-fuchsia",
    bgColorRaw: "rgba(217, 70, 239, 0.2)",
    iconColorRaw: "#e879f9",
    isImage: false,
  },
  tracked_todos: {
    icon: "ClipboardIcon",
    bgColor: "bg-tag-yellow-soft backdrop-blur",
    iconColor: "text-tag-yellow",
    bgColorRaw: "rgba(245, 158, 11, 0.2)",
    iconColorRaw: "#fbbf24",
    isImage: false,
  },
  finish_task: {
    icon: "CheckmarkCircle02Icon",
    bgColor: "bg-tag-green-soft backdrop-blur",
    iconColor: "text-tag-green",
    bgColorRaw: "rgba(16, 185, 129, 0.2)",
    iconColorRaw: "#34d399",
    isImage: false,
  },
  approvals: {
    icon: "ShieldIcon",
    bgColor: "bg-tag-yellow-soft backdrop-blur",
    iconColor: "text-tag-yellow",
    bgColorRaw: "rgba(245, 158, 11, 0.2)",
    iconColorRaw: "#fbbf24",
    isImage: false,
  },
  skills: {
    icon: "BodyPartMuscleIcon",
    bgColor: "bg-tag-red-soft backdrop-blur",
    iconColor: "text-tag-red",
    bgColorRaw: "rgba(244, 63, 94, 0.2)",
    iconColorRaw: "#fb7185",
    isImage: false,
  },
  context: {
    icon: "PuzzleIcon",
    bgColor: "bg-tag-green-soft backdrop-blur",
    iconColor: "text-tag-green",
    bgColorRaw: "rgba(132, 204, 22, 0.2)",
    iconColorRaw: "#a3e635",
    isImage: false,
  },
  plan_tasks: {
    icon: "TaskDailyIcon",
    bgColor: "bg-tag-violet-soft backdrop-blur",
    iconColor: "text-tag-violet",
    bgColorRaw: "rgba(139, 92, 246, 0.2)",
    iconColorRaw: "#a78bfa",
    isImage: false,
  },
  // Desktop-executed tools (GAIA desktop app). The category entry covers
  // the tool thread's stacked icons; the per-tool entries give the loading
  // indicator an accurate icon for each action.
  desktop: {
    icon: "ComputerIcon",
    bgColor: "bg-tag-blue-soft backdrop-blur",
    iconColor: "text-tag-blue",
    bgColorRaw: "rgba(14, 165, 233, 0.2)",
    iconColorRaw: "#38bdf8",
    isImage: false,
  },
  take_screenshot: {
    icon: "Camera01Icon",
    bgColor: "bg-tag-blue-soft backdrop-blur",
    iconColor: "text-tag-blue",
    bgColorRaw: "rgba(14, 165, 233, 0.2)",
    iconColorRaw: "#38bdf8",
    isImage: false,
  },
  read_clipboard: {
    icon: "ClipboardIcon",
    bgColor: "bg-tag-blue-soft backdrop-blur",
    iconColor: "text-tag-blue",
    bgColorRaw: "rgba(14, 165, 233, 0.2)",
    iconColorRaw: "#38bdf8",
    isImage: false,
  },
  write_clipboard: {
    icon: "Copy01Icon",
    bgColor: "bg-tag-blue-soft backdrop-blur",
    iconColor: "text-tag-blue",
    bgColorRaw: "rgba(14, 165, 233, 0.2)",
    iconColorRaw: "#38bdf8",
    isImage: false,
  },
  open_app: {
    icon: "AppStoreIcon",
    bgColor: "bg-tag-blue-soft backdrop-blur",
    iconColor: "text-tag-blue",
    bgColorRaw: "rgba(14, 165, 233, 0.2)",
    iconColorRaw: "#38bdf8",
    isImage: false,
  },
  open_url: {
    icon: "Globe02Icon",
    bgColor: "bg-tag-blue-soft backdrop-blur",
    iconColor: "text-tag-blue",
    bgColorRaw: "rgba(14, 165, 233, 0.2)",
    iconColorRaw: "#38bdf8",
    isImage: false,
  },
  list_windows: {
    icon: "WindowsNewIcon",
    bgColor: "bg-tag-blue-soft backdrop-blur",
    iconColor: "text-tag-blue",
    bgColorRaw: "rgba(14, 165, 233, 0.2)",
    iconColorRaw: "#38bdf8",
    isImage: false,
  },
  workflows: {
    icon: "ZapIcon",
    bgColor: "bg-tag-yellow-soft backdrop-blur",
    iconColor: "text-tag-yellow",
    bgColorRaw: "rgba(234, 179, 8, 0.2)",
    iconColorRaw: "#facc15",
    isImage: false,
  },
  playbooks: {
    icon: "BookBookmark02Icon",
    bgColor: "bg-tag-violet-soft backdrop-blur",
    iconColor: "text-tag-violet",
    bgColorRaw: "rgba(139, 92, 246, 0.2)",
    iconColorRaw: "#a78bfa",
    isImage: false,
  },
  unknown: {
    icon: "ToolsIcon",
    bgColor: "bg-ink-faint backdrop-blur",
    iconColor: "text-ink-muted",
    bgColorRaw: "rgba(113, 113, 122, 0.2)",
    iconColorRaw: "#a1a1aa",
    isImage: false,
  },
};

export function getToolIconConfig(
  category: string,
): ToolIconConfig | undefined {
  const normalizedCategory = normalizeCategoryName(category);
  const aliasedCategory =
    iconAliases[normalizedCategory] ||
    iconAliases[category] ||
    normalizedCategory;
  const finalCategory = normalizeCategoryName(aliasedCategory);

  let config = toolIconConfigs[finalCategory];

  if (!config) {
    const matchingConfig = Object.entries(toolIconConfigs).find(
      ([key]) => normalizeCategoryName(key) === finalCategory,
    );
    if (matchingConfig) config = matchingConfig[1];
  }

  return config;
}

/**
 * Proper display name for a tool/integration id. The authenticated app can read
 * a name off the integrations catalog, but public pages have no catalog — this
 * keeps "googlecalendar" from rendering as "Googlecalendar" there.
 */
const TOOL_DISPLAY_NAMES: Record<string, string> = {
  gaia: "GAIA",
  gmail: "Gmail",
  googlecalendar: "Google Calendar",
  googledocs: "Google Docs",
  googlesheets: "Google Sheets",
  googledrive: "Google Drive",
  github: "GitHub",
  linkedin: "LinkedIn",
  whatsapp: "WhatsApp",
  youtube: "YouTube",
  todos: "Todos",
  reminders: "Reminders",
  documents: "Documents",
  memory: "Memory",
  search: "Search",
};

export function getToolDisplayName(category: string): string {
  const normalized = normalizeCategoryName(category);
  const known = TOOL_DISPLAY_NAMES[normalized];
  if (known) return known;
  return category.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function getCategoryInitial(category: string): string {
  const name = category.replace(/_/g, " ");
  return name.charAt(0).toUpperCase();
}

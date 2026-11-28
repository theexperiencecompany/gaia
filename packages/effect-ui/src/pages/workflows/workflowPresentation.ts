/**
 * Display helpers for the workflows port, copied from the React card's sources:
 * - apps/web/src/features/workflows/triggers/utils.ts (registry lookup)
 * - libs/shared/ts/src/workflows/triggerDisplay.ts (labels + integration ids)
 * - apps/web/src/features/workflows/utils/cronUtils.ts (schedule descriptions)
 * - apps/web/src/features/workflows/components/shared/workflowCardHelpers.ts
 * - apps/web/src/features/workflows/utils/creator.ts
 * - libs/shared/ts/src/utils/formatters.ts (run counts)
 *
 * React-free on purpose: packages/effect-ui/src may not import from the app.
 */

import {
  WORKFLOW_ICON_ALIASES,
  WORKFLOW_TOOL_ICONS,
  type WorkflowToolIcon,
} from "./workflowIconData.generated";

/** The trigger fields the cards read. */
export interface TriggerConfigLike {
  readonly type: string;
  readonly trigger_name?: string | null | undefined;
  readonly cron_expression?: string | null | undefined;
  readonly next_run?: string | null | undefined;
}

/** `TriggerDisplayConfig` from the shared registry. */
interface TriggerDisplayConfig {
  readonly type: string;
  readonly trigger_name?: string | null | undefined;
}

export interface TriggerDisplayInfo {
  readonly label: string;
  readonly integrationId: string | null;
}

interface TriggerDisplayEntry {
  readonly triggerSlugs: readonly string[];
  readonly getDisplayInfo: (config: TriggerDisplayConfig) => TriggerDisplayInfo;
}

// Copied verbatim from libs/shared/ts/src/workflows/triggerDisplay.ts.
const displayEntries: readonly TriggerDisplayEntry[] = [
  {
    triggerSlugs: ["asana_task_trigger"],
    getDisplayInfo: () => ({
      label: "on new task",
      integrationId: "asana",
    }),
  },
  {
    triggerSlugs: ["calendar_event_created", "calendar_event_starting_soon"],
    getDisplayInfo: (config) => {
      const triggerName = config.trigger_name || config.type;
      return {
        label:
          triggerName === "calendar_event_starting_soon"
            ? "event starting soon"
            : "on new calendar event",
        integrationId: "googlecalendar",
      };
    },
  },
  {
    triggerSlugs: [
      "github_commit_event",
      "github_pr_event",
      "github_star_added",
      "github_issue_added",
    ],
    getDisplayInfo: (config) => {
      const triggerSlug = config.trigger_name || config.type;
      const labels: Readonly<Record<string, string>> = {
        github_commit_event: "on new commit",
        github_pr_event: "on PR update",
        github_star_added: "on new star",
        github_issue_added: "on new issue",
      };
      return {
        label: labels[triggerSlug] ?? "on github event",
        integrationId: "github",
      };
    },
  },
  {
    triggerSlugs: [
      "gmail_new_message",
      "email",
      "gmail_poll_inbox",
      "gmail_email_sent",
    ],
    getDisplayInfo: (config) => ({
      label:
        config.trigger_name === "gmail_email_sent"
          ? "on sent emails"
          : "on new emails",
      integrationId: "gmail",
    }),
  },
  {
    triggerSlugs: [
      "google_docs_new_document",
      "google_docs_document_deleted",
      "google_docs_document_updated",
    ],
    getDisplayInfo: (config) => {
      const triggerName = config.trigger_name || config.type;
      let label = "on new document";
      if (triggerName === "google_docs_document_deleted")
        label = "on document deleted";
      if (triggerName === "google_docs_document_updated")
        label = "on document updated";
      return { label, integrationId: "googledocs" };
    },
  },
  {
    triggerSlugs: ["google_sheets_new_row", "google_sheets_new_sheet"],
    getDisplayInfo: (config) => {
      const triggerName = config.trigger_name || config.type;
      return {
        label:
          triggerName === "google_sheets_new_row"
            ? "on new row"
            : "on new sheet",
        integrationId: "googlesheets",
      };
    },
  },
  {
    triggerSlugs: [
      "linear_issue_created",
      "linear_issue_updated",
      "linear_comment_added",
    ],
    getDisplayInfo: (config) => {
      const triggerName = config.trigger_name || config.type;
      let label = "on linear event";
      if (triggerName === "linear_issue_created") label = "on new issue";
      if (triggerName === "linear_issue_updated") label = "on issue updated";
      if (triggerName === "linear_comment_added") label = "on new comment";
      return { label, integrationId: "linear" };
    },
  },
  {
    triggerSlugs: ["manual"],
    getDisplayInfo: () => ({
      label: "manual trigger",
      integrationId: null,
    }),
  },
  {
    triggerSlugs: [
      "notion_new_page_in_db",
      "notion_page_updated",
      "notion_page_content_updated",
    ],
    getDisplayInfo: (config) => {
      const triggerName = config.trigger_name || config.type;
      let label = "on notion event";
      if (triggerName === "notion_new_page_in_db") label = "on new page in db";
      if (triggerName === "notion_page_updated") label = "on page updated";
      if (triggerName === "notion_page_content_updated")
        label = "on page content updated";
      return { label, integrationId: "notion" };
    },
  },
  {
    triggerSlugs: ["schedule"],
    getDisplayInfo: () => ({
      label: "scheduled",
      integrationId: null,
    }),
  },
  {
    triggerSlugs: ["slack_new_message", "slack_channel_created"],
    getDisplayInfo: (config) => {
      const triggerName = config.trigger_name || config.type;
      return {
        label:
          triggerName === "slack_channel_created"
            ? "on channel created"
            : "on new message",
        integrationId: "slack",
      };
    },
  },
  {
    triggerSlugs: ["todoist_new_task_created"],
    getDisplayInfo: () => ({
      label: "on new task",
      integrationId: "todoist",
    }),
  },
];

const slugToDisplayEntry = new Map<string, TriggerDisplayEntry>();
for (const entry of displayEntries) {
  for (const slug of entry.triggerSlugs) {
    slugToDisplayEntry.set(slug, entry);
  }
}

const getTriggerDisplayInfoBySlug = (
  slug: string,
  config: TriggerDisplayConfig,
): TriggerDisplayInfo | undefined =>
  slugToDisplayEntry.get(slug)?.getDisplayInfo(config);

interface CronSchedule {
  readonly type: "daily" | "weekly" | "monthly" | "yearly" | "custom";
  readonly minute?: number | undefined;
  readonly hour?: number | undefined;
  readonly dayOfWeek?: number | undefined;
  readonly dayOfMonth?: number | undefined;
  readonly month?: number | undefined;
  readonly customExpression?: string | undefined;
}

// Copied from apps/web/src/features/workflows/utils/cronUtils.ts.
const parseCronExpression = (cron: string): CronSchedule => {
  const parts = cron.split(" ");
  if (parts.length !== 5) {
    return { type: "custom", customExpression: cron };
  }

  const [minute, hour, dayOfMonth, month, dayOfWeek] = parts;
  const isSimpleInt = (value: string) => /^\d+$/.test(value);

  if (
    isSimpleInt(minute) &&
    isSimpleInt(hour) &&
    dayOfMonth === "*" &&
    month === "*" &&
    dayOfWeek === "*"
  ) {
    return {
      type: "daily",
      minute: Number.parseInt(minute, 10),
      hour: Number.parseInt(hour, 10),
    };
  }

  if (
    isSimpleInt(minute) &&
    isSimpleInt(hour) &&
    dayOfMonth === "*" &&
    month === "*" &&
    isSimpleInt(dayOfWeek)
  ) {
    return {
      type: "weekly",
      minute: Number.parseInt(minute, 10),
      hour: Number.parseInt(hour, 10),
      dayOfWeek: Number.parseInt(dayOfWeek, 10),
    };
  }

  if (
    isSimpleInt(minute) &&
    isSimpleInt(hour) &&
    isSimpleInt(dayOfMonth) &&
    month === "*" &&
    dayOfWeek === "*"
  ) {
    return {
      type: "monthly",
      minute: Number.parseInt(minute, 10),
      hour: Number.parseInt(hour, 10),
      dayOfMonth: Number.parseInt(dayOfMonth, 10),
    };
  }

  if (
    isSimpleInt(minute) &&
    isSimpleInt(hour) &&
    isSimpleInt(dayOfMonth) &&
    isSimpleInt(month) &&
    dayOfWeek === "*"
  ) {
    return {
      type: "yearly",
      minute: Number.parseInt(minute, 10),
      hour: Number.parseInt(hour, 10),
      dayOfMonth: Number.parseInt(dayOfMonth, 10),
      month: Number.parseInt(month, 10),
    };
  }

  return { type: "custom", customExpression: cron };
};

const formatCronTime = (hour: number, minute: number): string => {
  const ampm = hour >= 12 ? "PM" : "AM";
  const displayHour = hour > 12 ? hour - 12 : hour === 0 ? 12 : hour;
  const displayMinute = minute.toString().padStart(2, "0");
  return `${displayHour}:${displayMinute} ${ampm}`;
};

const DAY_NAMES = [
  "Sunday",
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
];

const MONTH_NAMES = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

export const getScheduleDescription = (cron: string): string => {
  const schedule = parseCronExpression(cron);

  switch (schedule.type) {
    case "daily":
      return `Daily at ${formatCronTime(schedule.hour ?? 0, schedule.minute ?? 0)}`;
    case "weekly":
      return `Every ${DAY_NAMES[schedule.dayOfWeek ?? 0]} at ${formatCronTime(
        schedule.hour ?? 0,
        schedule.minute ?? 0,
      )}`;
    case "monthly": {
      const dayOfMonth = schedule.dayOfMonth ?? 1;
      const ordinal =
        dayOfMonth === 1
          ? "1st"
          : dayOfMonth === 2
            ? "2nd"
            : dayOfMonth === 3
              ? "3rd"
              : `${dayOfMonth}th`;
      return `Monthly on the ${ordinal} at ${formatCronTime(
        schedule.hour ?? 0,
        schedule.minute ?? 0,
      )}`;
    }
    case "yearly":
      return `Yearly on ${MONTH_NAMES[(schedule.month ?? 1) - 1]} ${
        schedule.dayOfMonth ?? 1
      } at ${formatCronTime(schedule.hour ?? 0, schedule.minute ?? 0)}`;
    case "custom":
      return `Custom: ${schedule.customExpression}`;
  }
};

/** The label and integration id the card's TriggerDisplay renders. */
export const getTriggerDisplayInfo = (
  config: TriggerConfigLike,
): TriggerDisplayInfo => {
  const rawTriggerSlug = config.trigger_name || config.type;
  const displayInfo = getTriggerDisplayInfoBySlug(rawTriggerSlug, config) ?? {
    label: "unknown trigger",
    integrationId: null,
  };

  if (
    config.type === "schedule" &&
    typeof config.cron_expression === "string"
  ) {
    const description = getScheduleDescription(config.cron_expression);
    if (description) {
      return { ...displayInfo, label: description };
    }
  }

  return displayInfo;
};

/** The card title-cases the registry label word by word. */
export const titleCaseTriggerLabel = (label: string): string =>
  label
    .split(" ")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
    .join(" ");

const getRelativeTime = (nextRun: Date, now: Date): string => {
  const diffMs = nextRun.getTime() - now.getTime();
  const totalMinutes = Math.floor(diffMs / (1000 * 60));
  const totalHours = Math.floor(totalMinutes / 60);
  const totalDays = Math.floor(totalHours / 24);
  const remHours = totalHours % 24;
  const remMinutes = totalMinutes % 60;

  if (totalDays > 0) {
    return remHours > 0 ? `in ${totalDays}d ${remHours}h` : `in ${totalDays}d`;
  }
  if (totalHours > 0) {
    return remMinutes > 0
      ? `in ${totalHours}h ${remMinutes}m`
      : `in ${totalHours}h`;
  }
  if (totalMinutes > 0) return `in ${totalMinutes}m`;
  return "soon";
};

/** "in 2h"-style next-run text for a scheduled workflow, or null. */
export const getNextRunDisplay = (
  config: TriggerConfigLike,
  now: Date = new Date(),
): string | null => {
  if (config.type !== "schedule" || !config.next_run) return null;

  const nextRun = new Date(config.next_run);
  if (nextRun.getTime() > now.getTime()) {
    return getRelativeTime(nextRun, now);
  }

  return null;
};

const SYSTEM_CREATOR_ID = "system";
const GAIA_LOGO_SRC = "/brand/gaia_logo.svg";

export interface ResolvableCreator {
  readonly id?: string | null | undefined;
  readonly name?: string | null | undefined;
  readonly avatar?: string | null | undefined;
}

export const isSystemCreator = (
  creator: ResolvableCreator | null | undefined,
): boolean => creator?.id === SYSTEM_CREATOR_ID;

export const resolveCreatorAvatar = (
  creator: ResolvableCreator | null | undefined,
): string | undefined => {
  if (isSystemCreator(creator)) return GAIA_LOGO_SRC;
  return creator?.avatar ?? undefined;
};

export const resolveCreatorName = (
  creator: ResolvableCreator | null | undefined,
): string => {
  if (isSystemCreator(creator)) return "GAIA Team";
  return creator?.name?.trim() || "Unknown";
};

const formatCompactNumber = (num: number): string => {
  if (num === 0) return "0";

  const absNum = Math.abs(num);
  const sign = num < 0 ? "-" : "";

  if (absNum < 1000) return sign + absNum.toString();

  if (absNum < 1_000_000) {
    const thousands = absNum / 1000;
    return (
      sign +
      (thousands % 1 === 0 ? thousands.toFixed(0) : thousands.toFixed(1)) +
      "k"
    );
  }

  if (absNum < 1_000_000_000) {
    const millions = absNum / 1_000_000;
    return (
      sign +
      (millions % 1 === 0 ? millions.toFixed(0) : millions.toFixed(1)) +
      "M"
    );
  }

  const billions = absNum / 1_000_000_000;
  return (
    sign +
    (billions % 1 === 0 ? billions.toFixed(0) : billions.toFixed(1)) +
    "B"
  );
};

export const formatRunCount = (count: number): string => {
  if (count === 0) return "Never run";
  if (count === 1) return "Ran once";
  return `${formatCompactNumber(count)} runs`;
};

export const missingIntegrationsMessage = (
  missingIntegrations: readonly { readonly name: string }[],
): string =>
  `Connect ${missingIntegrations.map((integration) => integration.name).join(", ")} to enable this workflow.`;

/** `normalizeCategoryName` from the shared tool icon config. */
export const normalizeCategoryName = (name: string): string => {
  if (!name) return "general";
  return name
    .toLowerCase()
    .trim()
    .replace(/[\s-]+/g, "_")
    .replace(/_+/g, "_")
    .replace(/(?:^_|_$)/g, "");
};

/** `getToolIconConfig` with the shared aliases, or undefined. */
export const resolveToolIcon = (
  category: string,
): WorkflowToolIcon | undefined => {
  const normalized = normalizeCategoryName(category);
  const aliased =
    WORKFLOW_ICON_ALIASES[normalized] ??
    WORKFLOW_ICON_ALIASES[category] ??
    normalized;
  const final = normalizeCategoryName(aliased);

  const direct = WORKFLOW_TOOL_ICONS[final];
  if (direct) return direct;
  for (const [key, config] of Object.entries(WORKFLOW_TOOL_ICONS)) {
    if (normalizeCategoryName(key) === final) return config;
  }
  return undefined;
};

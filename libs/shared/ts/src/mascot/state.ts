import type {
  ToolProgress,
  ToolTimeline,
  WeatherReport,
} from "../api/generated";
import type { CalendarFetchData, CalendarOptions } from "../chat";
import {
  type ConversationView,
  cardData,
  DISPLAY_STATE,
  LIVE_WORK_STATUS,
  type LoadingRow,
  REPLY_OUTCOME,
  SCREEN_ITEM_KIND,
} from "../conversation";
import { getToolLogoPath } from "../icons";

/** Everything GAIA can act out, by the animated file's own names. */
export const MASCOT_STATES = [
  "idle",
  "listening",
  "thinking",
  "searching",
  "reading",
  "writing",
  "coding",
  "email",
  "sending",
  "scheduling",
  "reminding",
  "remembering",
  "checklist",
  "browsing",
  "creating",
  "delegating",
  "automating",
  "connecting",
  "files",
  "weather",
  "places",
  "nothing",
  "paying",
  "needsYou",
  "done",
  "stuck",
  "asleep",
  "love",
  "morningBrief",
  "posting",
  "chatting",
  "meeting",
  "shopping",
  "analysing",
  "diagramming",
  "screenshot",
  "learning",
  "downloading",
  "support",
  "waiting",
  "pairing",
  "lowOnCredits",
  "celebrating",
] as const;

export type MascotState = (typeof MASCOT_STATES)[number];
export type MascotSky =
  | "sunny"
  | "cloudy"
  | "windy"
  | "rain"
  | "storm"
  | "snow";

/** What GAIA acts out, with the real information it does it with. */
export interface MascotActivity {
  state: MascotState;
  sky?: MascotSky;
  /** The date a calendar lands on. */
  date?: { day: number; month: string };
  /** The logo of the app it is working in, which it holds up. */
  app?: string;
  /** A picture that falls in from above. */
  dropped?: string;
  /** Something it holds in front of it to read: `size` across on a ball of 400, turned over `turns` times. */
  paper?: { src: string; size: number; mood: string; turns?: number };
  /** A few words on a sign. */
  sign?: string;
  /** A mood it keeps, by the animated file's own name. */
  mood?: string;
  /** A picture in lit pixels instead of its eyes: rows split by "/", "#" lit and "." dark. */
  pixels?: string;
}

/** GAIA's own tools, by name. */
const TOOL_STATES: Readonly<Record<string, MascotState>> = {
  web_search_tool: "searching",
  deep_research: "searching",
  fetch_webpages: "reading",
  download: "downloading",
  search_uploaded_files: "files",
  gather_context: "remembering",
  get_weather: "weather",
  generate_image: "creating",
  create_flowchart: "diagramming",
  browser_task: "browsing",
  take_screenshot: "screenshot",
  read_clipboard: "reading",
  write_clipboard: "writing",
  open_app: "browsing",
  open_url: "browsing",
  list_windows: "browsing",
  grep: "coding",
  edit: "coding",
  bash: "coding",
  write: "coding",
  read: "coding",
  query_json: "analysing",
  spawn_subagent: "delegating",
  handoff: "delegating",
  call_executor: "delegating",
  create_support_ticket: "support",
  read_manual: "reading",
  get_subscription_details: "paying",
  create_upgrade_link: "paying",
  connect_integration: "connecting",
  add_custom_mcp_server: "connecting",
  disconnect_integration: "connecting",
  list_devices: "pairing",
  add_device: "pairing",
  approve_device_pairing: "pairing",
  run_on_device: "coding",
  send_notification: "reminding",
  subscribe_todo_to_trigger: "automating",
  unsubscribe_todo_from_trigger: "automating",
  list_trigger_fields: "automating",
  get_todo_statistics: "analysing",
  get_todos_summary: "analysing",
  create_skill: "learning",
  save_learned_skill: "learning",
};

/** GAIA's own tool categories, for a tool not named above. */
const CATEGORY_STATES: Readonly<Record<string, MascotState>> = {
  search: "searching",
  documents: "files",
  notifications: "reminding",
  account: "connecting",
  tracked_todos: "checklist",
  todos: "checklist",
  reminders: "reminding",
  skills: "learning",
  workflows: "automating",
  playbooks: "learning",
  support: "support",
  billing: "paying",
  manual: "reading",
  memory: "remembering",
  integrations: "connecting",
  instructions: "writing",
  development: "coding",
  creative: "creating",
  weather: "weather",
  context: "remembering",
  browser: "browsing",
  desktop: "browsing",
};

/** Integrations: what GAIA does when it looks something up there, and when it changes or sends something. */
const APP_STATES: Readonly<
  Record<string, { look: MascotState; change: MascotState }>
> = {
  gmail: { look: "email", change: "sending" },
  outlook: { look: "email", change: "sending" },
  agentmail: { look: "email", change: "sending" },
  slack: { look: "chatting", change: "chatting" },
  microsoft_teams: { look: "chatting", change: "chatting" },
  googlecalendar: { look: "scheduling", change: "scheduling" },
  calcom: { look: "scheduling", change: "scheduling" },
  calendly: { look: "scheduling", change: "scheduling" },
  zoom: { look: "meeting", change: "meeting" },
  googlemeet: { look: "meeting", change: "meeting" },
  googledocs: { look: "reading", change: "writing" },
  notion: { look: "reading", change: "writing" },
  googlesheets: { look: "analysing", change: "analysing" },
  airtable: { look: "analysing", change: "analysing" },
  posthog: { look: "analysing", change: "analysing" },
  hubspot: { look: "analysing", change: "writing" },
  googledrive: { look: "files", change: "files" },
  dropbox: { look: "files", change: "files" },
  google_maps: { look: "places", change: "places" },
  yelp: { look: "places", change: "places" },
  todoist: { look: "checklist", change: "checklist" },
  googletasks: { look: "checklist", change: "checklist" },
  asana: { look: "checklist", change: "checklist" },
  trello: { look: "checklist", change: "checklist" },
  clickup: { look: "checklist", change: "checklist" },
  linear: { look: "checklist", change: "checklist" },
  jira: { look: "checklist", change: "checklist" },
  github: { look: "coding", change: "coding" },
  context7: { look: "reading", change: "reading" },
  deepwiki: { look: "reading", change: "reading" },
  hackernews: { look: "reading", change: "reading" },
  reddit: { look: "reading", change: "posting" },
  perplexity: { look: "searching", change: "searching" },
  twitter: { look: "reading", change: "posting" },
  linkedin: { look: "reading", change: "posting" },
  instagram: { look: "reading", change: "posting" },
  instacart: { look: "shopping", change: "shopping" },
};

type ToolNames = Pick<ToolProgress, "tool_name" | "tool_category">;

const CHANGES =
  /(^|_)(send|reply|forward|post|publish|create|update|append|insert|write|add|share|upload|tweet|comment|edit|patch)(_|$)/;
const DRAFTS = /(^|_)drafts?(_|$)/;
const SENDS = /(^|_)send(_|$)/;

/** The app a tool belongs to: its category, else what its name starts with. */
function appOf(tool: ToolNames): string | undefined {
  const category = tool.tool_category.toLowerCase();
  if (category in APP_STATES) return category;
  const name = tool.tool_name.toLowerCase();
  return Object.keys(APP_STATES).find((id) => name.startsWith(`${id}_`));
}

/** Acts that already show what is happening better than a logo would. */
const SPEAKS_FOR_ITSELF: ReadonlySet<MascotState> = new Set([
  "email",
  "sending",
  "scheduling",
  "meeting",
  "places",
  "shopping",
  "files",
]);

/** The logo GAIA holds up while a tool runs, when the app says more than the act. */
export function appInHand(tool: ToolNames): string | undefined {
  const app = appOf(tool);
  if (!app || SPEAKS_FOR_ITSELF.has(stateForTool(tool))) return undefined;
  return getToolLogoPath(app) ?? undefined;
}

/** What GAIA acts out while one tool runs; thinking for a tool it has no act for. */
export function stateForTool(tool: ToolNames): MascotState {
  const name = tool.tool_name.toLowerCase();
  const category = tool.tool_category.toLowerCase();
  const own = TOOL_STATES[name];
  if (own) return own;
  const app = APP_STATES[appOf(tool) ?? ""];
  if (!app) return CATEGORY_STATES[category] ?? "thinking";
  if (!CHANGES.test(name)) return app.look;
  // Saving a draft is writing; only sending one sends.
  return DRAFTS.test(name) && !SENDS.test(name) ? "writing" : app.change;
}

const STORM = new Set(["thunderstorm", "tornado"]);
const RAIN = new Set(["rain", "drizzle"]);
/** Wind this fast, in metres a second, is what the day feels like when nothing is falling. */
const WINDY_MS = 10;

/** The sky a weather card reports. */
function skyOf(card: unknown): MascotSky | undefined {
  const report = card as Partial<WeatherReport> | undefined;
  const main = report?.weather?.[0]?.main?.toLowerCase();
  if (!main) return undefined;
  if (STORM.has(main)) return "storm";
  if (main === "snow") return "snow";
  if (RAIN.has(main)) return "rain";
  if (main === "squall" || (report?.wind?.speed ?? 0) >= WINDY_MS)
    return "windy";
  return main === "clear" ? "sunny" : "cloudy";
}

const MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(" ");

/** The calendar day an event starts on, read as written: "2026-12-24T09:00+05:30" is the 24th everywhere. */
function dayOf(start: string | null | undefined): MascotActivity["date"] {
  const [, month, day] = /^\d{4}-(\d{2})-(\d{2})/.exec(start ?? "") ?? [];
  const name = MONTHS[Number(month) - 1];
  return name ? { day: Number(day), month: name } : undefined;
}

/** The first event a calendar card shows: one GAIA found, or one it proposes. */
function eventDay(timeline: ToolTimeline): MascotActivity["date"] {
  const found = cardData(timeline, "calendar_fetch_data")[0] as
    | Partial<CalendarFetchData>
    | undefined;
  const proposed = cardData(timeline, "calendar_options")[0] as
    | Partial<CalendarOptions>
    | undefined;
  return dayOf(found?.start_time ?? proposed?.start);
}

/** The timeline still being written: the newest reply's, else the newest running work's. */
function liveTimeline(view: ConversationView): ToolTimeline | undefined {
  const draft = view.drafts.at(-1);
  if (draft) return draft.content.timeline;
  const works = view.items.filter(
    (item) => item.kind === SCREEN_ITEM_KIND.WORK,
  );
  return works.filter(({ status }) => LIVE_WORK_STATUS.has(status)).at(-1)
    ?.timeline;
}

/** What GAIA acts out for what the server says it is doing in a conversation. */
export function activityOf(
  view: ConversationView,
  loading: LoadingRow,
): MascotActivity {
  if (!loading.visible) return { state: "idle" };
  if (loading.status === DISPLAY_STATE.AWAITING_APPROVAL)
    return { state: "needsYou" };
  if (loading.progress) {
    const timeline = liveTimeline(view);
    return {
      state: stateForTool(loading.progress),
      app: appInHand(loading.progress),
      sky: timeline && skyOf(cardData(timeline, "weather_data").at(-1)),
      date: timeline && eventDay(timeline),
    };
  }
  const isWriting = view.drafts
    .at(-1)
    ?.content.bubbles.some((bubble) => bubble.trim());
  return { state: isWriting ? "writing" : "thinking" };
}

/** How GAIA takes the end of its turn: stuck when its last reply failed. */
export function endingOf(view: ConversationView): MascotState {
  const last = view.items.at(-1);
  return last?.kind === SCREEN_ITEM_KIND.REPLY &&
    last.outcome === REPLY_OUTCOME.FAILED
    ? "stuck"
    : "done";
}

import type {
  ToolProgress,
  ToolTimeline,
  WeatherReport,
} from "@shared/api/generated";
import { TOOL_FIXTURES } from "@shared/chat/fixtures";
import type { MascotSky } from "@shared/mascot/activity";

/** One tool GAIA uses, as the server words it, with the cards it has already put up. */
export interface MadeUpTool {
  name: string;
  tool: string;
  category: string;
  message: string;
  app?: string;
  cards?: Readonly<Record<string, unknown>>;
}

/** What a card of the tool gallery shows. */
const cardOf = (name: string): unknown =>
  TOOL_FIXTURES.find(({ toolName }) => toolName === name)?.data;

const report = cardOf("weather_data") as WeatherReport;
const weather = (main: string, wind = 2) => ({
  weather_data: {
    ...report,
    weather: (report.weather ?? []).map((one) => ({ ...one, main })),
    wind: { ...report.wind, speed: wind },
  },
});

const SKIES: Readonly<Record<MascotSky, ReturnType<typeof weather>>> = {
  sunny: weather("Clear"),
  cloudy: weather("Clouds"),
  windy: weather("Clouds", 14),
  rain: weather("Rain"),
  storm: weather("Thunderstorm"),
  snow: weather("Snow"),
};

const own = (
  name: string,
  tool: string,
  category: string,
  message: string,
): MadeUpTool => ({ name, tool, category, message });

const inApp = (
  name: string,
  tool: string,
  category: string,
  app: string,
  message: string,
): MadeUpTool => ({ name, tool, category, app, message });

/** Every act a tool can have GAIA do, and the apps whose logo it holds up. */
export const TOOLS: readonly MadeUpTool[] = [
  own("Search the web", "web_search_tool", "search", "Searching the web"),
  own("Read a page", "fetch_webpages", "search", "Reading the page"),
  own("Remember", "gather_context", "context", "Looking back at what I know"),
  own(
    "Look in files",
    "search_uploaded_files",
    "documents",
    "Going through your files",
  ),
  own("Download", "download", "documents", "Downloading the report"),
  own("Create an image", "generate_image", "creative", "Painting your picture"),
  own(
    "Draw a diagram",
    "create_flowchart",
    "creative",
    "Drawing the flowchart",
  ),
  own("Browse", "browser_task", "browser", "Opening the booking page"),
  own("Take a screenshot", "take_screenshot", "desktop", "Taking a screenshot"),
  own("Code", "bash", "development", "Running the script"),
  own("Analyse", "query_json", "development", "Adding up the numbers"),
  own("Hand over", "spawn_subagent", "development", "Getting some help"),
  own("Todos", "create_todo", "todos", "Adding it to your list"),
  own("Remind", "create_reminder", "reminders", "Setting a reminder"),
  own("Automate", "create_workflow", "workflows", "Setting up the workflow"),
  own("Learn", "create_skill", "skills", "Learning how you like it"),
  own(
    "Connect an app",
    "connect_integration",
    "integrations",
    "Connecting Notion",
  ),
  own("Pair a computer", "add_device", "devices", "Pairing your computer"),
  own("Billing", "get_subscription_details", "billing", "Checking your plan"),
  own("Support", "create_support_ticket", "support", "Writing to support"),
  ...Object.entries(SKIES).map(([sky, cards]) => ({
    ...own(`Weather, ${sky}`, "get_weather", "weather", "Checking the weather"),
    cards,
  })),
  inApp(
    "Read email",
    "GMAIL_FETCH_MESSAGE",
    "gmail",
    "Gmail",
    "Reading the thread",
  ),
  inApp(
    "Write a draft",
    "GMAIL_CREATE_EMAIL_DRAFT",
    "gmail",
    "Gmail",
    "Writing the reply",
  ),
  inApp(
    "Send email",
    "GMAIL_SEND_EMAIL",
    "gmail",
    "Gmail",
    "Sending it to Sam",
  ),
  {
    ...inApp(
      "Calendar",
      "GOOGLECALENDAR_EVENTS_LIST",
      "googlecalendar",
      "Google Calendar",
      "Reading your calendar",
    ),
    cards: { calendar_fetch_data: cardOf("calendar_fetch_data") },
  },
  inApp(
    "Meeting",
    "ZOOM_CREATE_MEETING",
    "zoom",
    "Zoom",
    "Setting up the call",
  ),
  inApp(
    "Maps",
    "GOOGLE_MAPS_TEXT_SEARCH",
    "google_maps",
    "Google Maps",
    "Checking what is near you",
  ),
  inApp(
    "Shopping",
    "INSTACART_SEARCH",
    "instacart",
    "Instacart",
    "Filling the basket",
  ),
  inApp("Slack", "SLACK_SEND_MESSAGE", "slack", "Slack", "Telling the team"),
  inApp("Notion", "NOTION_CREATE_PAGE", "notion", "Notion", "Writing it up"),
  inApp(
    "Sheets",
    "GOOGLESHEETS_BATCH_GET",
    "googlesheets",
    "Google Sheets",
    "Reading the sheet",
  ),
  inApp(
    "GitHub",
    "GITHUB_LIST_ISSUES",
    "github",
    "GitHub",
    "Looking at the issues",
  ),
  inApp("Linear", "LINEAR_CREATE_ISSUE", "linear", "Linear", "Filing the bug"),
  inApp("Post", "TWITTER_CREATE_POST", "twitter", "X", "Posting it"),
];

const progressOf = ({
  tool,
  category,
  message,
  app,
}: MadeUpTool): ToolProgress => ({
  tool_name: tool,
  tool_category: category,
  message,
  integration_name: app ?? null,
  icon_url: null,
  show_category: app !== undefined,
});

/** The tools used so far as the server sends them, the last still running if `isRunning`. */
export function timelineOf(
  tools: readonly MadeUpTool[],
  isRunning: boolean,
): ToolTimeline {
  const last = isRunning ? tools.at(-1) : undefined;
  return {
    steps: tools.map((tool, index) => ({
      key: `step-${index}`,
      kind: "tool",
      data: {
        ...progressOf(tool),
        tool_call_id: `call-${index}`,
        inputs: {},
        output: tool === last ? null : "Done",
      },
    })),
    cards: Object.entries(last?.cards ?? {}).map(([name, data]) => ({
      key: name,
      card: { tool_name: name, tool_category: "", data, timestamp: null },
    })) as ToolTimeline["cards"],
    progress: last ? progressOf(last) : null,
  };
}

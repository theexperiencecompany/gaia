// Shared tool-data fixtures consumed by the web and mobile gallery pages.
// Each entry in `TOOL_FIXTURES` is the exact shape the production chat
// CARD_RENDERERS receive. Changing a fixture here changes both gallery sides.

import type { TodoResponse } from "../api/generated";
import type { ToolPayloadMap } from "../tool-utils/tool-data-map.types";
import type {
  CalendarDeleteOptions,
  CalendarEditOptions,
  CalendarFetchData,
  CalendarListFetchData,
  CodeData,
  ContactData,
  DeepResearchResults,
  EmailComposeData,
  EmailFetchData,
  EmailSentData,
  EmailThreadData,
  GoogleDocsData,
  MCPAppData,
  PeopleSearchData,
  RateLimitData,
  RedditData,
  TodoProgressData,
  TodoToolData,
  ToolCallEntry,
  TwitterSearchData,
  TwitterUserData,
  WeatherData,
  WorkflowCreatedData,
  WorkflowDraftData,
} from "./types";

/** A small histogram, so the code card has a real picture to show. */
const CHART_PICTURE =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAeAAAAEsCAMAAAAsIJBoAAADAFBMVEUYGBsAu/8/P0YAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAXsRdeAAACE0lEQVR42u3csQ2AMAxFQTv7D80CIKRIiNi+16bjcPsjJEmSJEmSJEmSJEmSJEmSJEmSJEmSJEmSJEmSJEmSJEmSJEmSJEmSJEnS4Fab8r7Vqsm/6gOwGwYswAIswAIswIABAxZgARZgARZgAQYswAKs3xB33wRYgAVYgAEDBgwYMGDAAizAAizAgAEDBgxYgAVYgAUYMGDAgAELsAALsAALMGDAgAEDDovvJ666775ZfHfBAizAAgwYMGDAgAEDFmABFmABBgwYMODWiPABAwYswAIMGDBgwIABAwYMWIAFWIABAwYMGDBgwIABC7AAAwYMGDBgwIABAxZgARZgwIABAwYMGLAAC7AAx6zF9/xg1T27rMG7YBcMGDBgwIAFWIABAwYMGDBgwIABC7AAAwYMGDBgwBDhAwYMWIABAwYMGDBgwIABAwYMEDBgwIABAwYMGDBgwIABAxZgwIABAwYMGDBgwIABCzBgwIABAwYMGDBgwIABAw6L73nQqntWWoN3wS4YMGDAgAELMGDAgAEDBgwRPmDAgAEDBgwYMGDAgAEDBgwYMGDAgAEDBgwYMGDAgAEDBgwYMGDAgAEDBgwYMGDAgCEOxYcI2BtgwIABAwYMGDBgwIABQwQMGDBgiPABAwYMGEZ5YB+8LX6fBfbub6UW3yVJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkt67ACWdcchsltmgAAAAAElFTkSuQmCC";

// ---------------------------------------------------------------------------
// Weather
// ---------------------------------------------------------------------------

const weatherFixture: WeatherData = {
  coord: { lon: -122.4194, lat: 37.7749 },
  weather: [
    {
      id: 803,
      main: "Clouds",
      description: "broken clouds",
      icon: "04d",
    },
  ],
  main: {
    temp: 18.5,
    feels_like: 17.8,
    temp_min: 15,
    temp_max: 22,
    pressure: 1015,
    humidity: 72,
  },
  wind: { speed: 4.2, deg: 270 },
  clouds: { all: 75 },
  dt: 1713369600,
  sys: {
    country: "US",
    sunrise: 1713353400,
    sunset: 1713401400,
  },
  timezone: -25200,
  visibility: 10000,
  id: 5391959,
  cod: 200,
  name: "San Francisco",
  location: { city: "San Francisco", country: "US", region: "California" },
  forecast: [
    {
      date: "2026-04-17",
      timestamp: 1713369600,
      temp_min: 13,
      temp_max: 21,
      humidity: 68,
      weather: { main: "Clear", description: "clear sky", icon: "01d" },
    },
    {
      date: "2026-04-18",
      timestamp: 1713456000,
      temp_min: 14,
      temp_max: 23,
      humidity: 65,
      weather: { main: "Clear", description: "sunny", icon: "01d" },
    },
    {
      date: "2026-04-19",
      timestamp: 1713542400,
      temp_min: 15,
      temp_max: 22,
      humidity: 70,
      weather: { main: "Clouds", description: "partly cloudy", icon: "02d" },
    },
    {
      date: "2026-04-20",
      timestamp: 1713628800,
      temp_min: 12,
      temp_max: 18,
      humidity: 78,
      weather: { main: "Rain", description: "light rain", icon: "10d" },
    },
    {
      date: "2026-04-21",
      timestamp: 1713715200,
      temp_min: 11,
      temp_max: 17,
      humidity: 82,
      weather: { main: "Rain", description: "moderate rain", icon: "10d" },
    },
  ],
};

// ---------------------------------------------------------------------------
// Search
// ---------------------------------------------------------------------------

const searchResultsFixture: ToolPayloadMap["search_results"] = {
  query: "latest react native 0.77 features",
  elapsed_time: 0.82,
  request_id: "req-fixture",
  response_time: 0.82,
  result_count: { web: 3, images: 3, videos: 0 },
  videos: [],
  web: [
    {
      title: "React Native 0.77 Release Notes",
      url: "https://reactnative.dev/blog/2026/01/15/version-0.77",
      content:
        "React Native 0.77 ships with the new Bridgeless architecture enabled by default and adopts React 19.",
      favicon: "https://reactnative.dev/img/favicon.ico",
    },
    {
      title: "What's new in React Native 0.77 — in depth",
      url: "https://blog.shopify.engineering/react-native-0-77",
      content:
        "Shopify's summary of Bridgeless, the new renderer, and gradle 8 migration.",
      favicon: "https://www.shopify.com/favicon.ico",
    },
    {
      title: "Migrating to RN 0.77 from 0.74",
      url: "https://expo.dev/blog/rn-077-migration",
      content:
        "Expo's migration guide covers native module changes and JSI updates.",
      favicon: "https://expo.dev/favicon.ico",
    },
  ],
  images: [
    "https://reactnative.dev/img/tiny_logo.png",
    "https://expo.dev/static/brand/square-228x228.png",
    "https://github.githubassets.com/images/modules/logos_page/GitHub-Mark.png",
  ],
  news: [
    {
      title: "React Native 0.77 launches with Bridgeless",
      url: "https://news.ycombinator.com/item?id=0001",
      content:
        "HN thread discussing the new architecture and its performance implications.",
      published_date: "2026-01-16",
    },
    {
      title: "Meta reports 30% memory improvements in RN 0.77",
      url: "https://theverge.com/2026/1/17/rn-077",
      content:
        "Meta engineering team published benchmark numbers showing memory gains.",
      published_date: "2026-01-17",
    },
  ],
  answer:
    "React Native 0.77 ships with Bridgeless architecture, React 19 support, and significant memory improvements.",
};

// ---------------------------------------------------------------------------
// Deep research
// ---------------------------------------------------------------------------

const deepResearchFixture: DeepResearchResults = {
  status: "complete",
  metadata: {
    elapsed_time: 34.2,
    total_content_size: 48_200,
    query: "impact of GLP-1 drugs on cardiovascular health",
  },
  sources: [
    {
      url: "https://www.nejm.org/doi/full/10.1056/NEJMoa230105",
      title: "Semaglutide in patients with heart failure",
      snippet:
        "Randomized trial showing 20% reduction in cardiovascular events.",
    },
    {
      url: "https://jamanetwork.com/journals/jama/fullarticle/2817921",
      title: "Long-term effects of GLP-1 on arterial health",
      snippet: "5-year follow-up indicates sustained cardiovascular benefit.",
    },
    {
      url: "https://www.thelancet.com/journals/lancet/article/PIIS0140-6736",
      title: "Meta-analysis of 12 GLP-1 trials",
      snippet:
        "Pooled analysis confirms mortality benefit across 40k patients.",
    },
  ],
  totalSources: 3,
  enhanced_results: [
    {
      title: "Semaglutide in patients with heart failure",
      url: "https://www.nejm.org/doi/full/10.1056/NEJMoa230105",
      full_content:
        "This landmark study demonstrated semaglutide reduced major adverse cardiovascular events by 20% over 3 years...",
    },
  ],
};

// ---------------------------------------------------------------------------
// Email
// ---------------------------------------------------------------------------

const emailFetchFixture: EmailFetchData[] = [
  {
    id: "mail-1",
    thread_id: "thread-1",
    from: "alex@vercel.com",
    from_name: "Alex from Vercel",
    subject: "Your deployment is ready",
    snippet:
      "Production deployment gaia-mobile.vercel.app has completed successfully in 42s. View the build logs…",
    time: "2026-04-17T10:24:00Z",
    date: "Apr 17",
    is_unread: true,
  },
  {
    id: "mail-2",
    thread_id: "thread-2",
    from: "billing@openai.com",
    from_name: "OpenAI Billing",
    subject: "Invoice #A1B2C3 for April 2026",
    snippet:
      "Thanks for your business. Your monthly invoice is now available. Total due: $128.42. Payment method…",
    time: "2026-04-17T08:10:00Z",
    date: "Apr 17",
    is_unread: false,
  },
  {
    id: "mail-3",
    thread_id: "thread-3",
    from: "sarah@linear.app",
    from_name: "Sarah Drasner",
    subject: "Re: mobile chat parity",
    snippet:
      "Looking great! One small nit on the weather card — the temp numeral could be heavier.",
    time: "2026-04-16T21:47:00Z",
    date: "Yesterday",
    is_unread: true,
  },
];

const emailThreadFixture: EmailThreadData = {
  thread_id: "thread-42",
  messages_count: 3,
  messages: [
    {
      id: "msg-1",
      from: "sarah@linear.app",
      subject: "Mobile chat gallery review",
      snippet: "Can we set up a side-by-side comparison page?",
      body: "Hey team — I think we should build a gallery page that renders every tool card with fixture data. That way we can diff web vs mobile in one shot. Thoughts?",
      time: "2026-04-16T18:00:00Z",
      content: "",
    },
    {
      id: "msg-2",
      from: "dhruv@heygaia.io",
      subject: "Re: Mobile chat gallery review",
      snippet: "+1, much faster than triggering real tool calls.",
      body: "+1. Much faster than triggering real tool calls every time. I'll spin up `/dev/tool-gallery` on both apps and share fixtures via @gaia/shared.",
      time: "2026-04-16T19:15:00Z",
      content: "",
    },
    {
      id: "msg-3",
      from: "sarah@linear.app",
      subject: "Re: Mobile chat gallery review",
      snippet: "Perfect — let me know when it's up.",
      body: "Perfect — let me know when it's up and I'll do a pass.",
      time: "2026-04-17T09:02:00Z",
      content: "",
    },
  ],
};

const emailComposeFixture: EmailComposeData[] = [
  {
    to: ["sarah@linear.app"],
    cc: ["dhruv@heygaia.io"],
    subject: "Mobile chat gallery is ready for review",
    body: "Hi Sarah,\n\nThe tool gallery is live at /dev/tool-gallery on both web and mobile. Same fixture data on both sides — just load and screenshot-diff.\n\nLet me know what jumps out.\n\nDhruv",
    bcc: [],
    draft_id: "draft-001",
    open_url: null,
    thread_id: null,
    is_html: false,
    attachments: [],
  },
];

const emailSentFixture: EmailSentData[] = [
  {
    message: "Email sent successfully",
    subject: "Mobile chat gallery is ready for review",
    message_id: "msg-sent-001",
    timestamp: "2026-04-17T10:32:00Z",
    recipients: ["sarah@linear.app", "dhruv@heygaia.io"],
  },
];

const contactsFixture: ContactData[] = [
  {
    name: "Sarah Drasner",
    email: "sarah@linear.app",
    phone: "+1 (555) 010-2200",
    resource_name: "people/c1001",
  },
  {
    name: "Alex Chen",
    email: "alex@vercel.com",
    phone: "+1 (555) 010-2201",
    resource_name: "people/c1002",
  },
  {
    name: "Priya Narayan",
    email: "priya@anthropic.com",
    phone: null,
    resource_name: "people/c1003",
  },
];

const peopleSearchFixture: PeopleSearchData[] = [
  {
    name: "Sarah Drasner",
    email: "sarah@linear.app",
    phone: "+1 (555) 010-2200",
    organization: "Linear",
    role: "VP Developer Experience",
    resource_name: "people/p1001",
  },
  {
    name: "Dhruv Maradiya",
    email: "dhruv@heygaia.io",
    phone: null,
    organization: "GAIA",
    role: "Founding Engineer",
    resource_name: "people/p1002",
  },
];

// ---------------------------------------------------------------------------
// Calendar
const calendarDeleteFixture: CalendarDeleteOptions[] = [
  {
    action: "delete",
    event_id: "evt-100",
    calendar_id: "primary",
    calendar_name: "Work",
    background_color: "#00bbff",
    summary: "Weekly 1:1",
    description: "Moved to Tuesdays.",
    start: {
      dateTime: "2026-04-18T15:00:00-07:00",
      timeZone: "America/Los_Angeles",
    },
    end: {
      dateTime: "2026-04-18T15:30:00-07:00",
      timeZone: "America/Los_Angeles",
    },
    original_query: "delete my 1:1 on Friday",
  },
];

const calendarEditFixture: CalendarEditOptions[] = [
  {
    action: "edit",
    event_id: "evt-200",
    calendar_id: "primary",
    calendar_name: "Work",
    background_color: "#00bbff",
    original_summary: "Design review",
    original_description: "Review Figma prototypes.",
    original_start: { dateTime: "2026-04-18T14:00:00-07:00" },
    original_end: { dateTime: "2026-04-18T14:30:00-07:00" },
    original_query: "move design review to 4pm",
    summary: "Design review",
    start: "2026-04-18T16:00:00-07:00",
    end: "2026-04-18T16:30:00-07:00",
    is_all_day: false,
    timezone: "America/Los_Angeles",
  },
];

const calendarFetchFixture: CalendarFetchData[] = [
  {
    summary: "Standup",
    start_time: "2026-04-17T09:30:00-07:00",
    end_time: "2026-04-17T09:45:00-07:00",
    calendar_name: "Work",
    background_color: "#00bbff",
  },
  {
    summary: "Focus block — mobile UI",
    start_time: "2026-04-17T10:00:00-07:00",
    end_time: "2026-04-17T12:00:00-07:00",
    calendar_name: "Work",
    background_color: "#10b981",
  },
  {
    summary: "Coffee with Priya",
    start_time: "2026-04-17T15:00:00-07:00",
    end_time: "2026-04-17T15:45:00-07:00",
    calendar_name: "Personal",
    background_color: "#f59e0b",
  },
  {
    summary: "Yoga",
    start_time: "2026-04-18T07:30:00-07:00",
    end_time: "2026-04-18T08:30:00-07:00",
    calendar_name: "Personal",
    background_color: "#a78bfa",
  },
];

const calendarListFixture: CalendarListFetchData[] = [
  {
    id: "primary",
    name: "Work",
    description: "My primary work calendar",
    backgroundColor: "#00bbff",
  },
  {
    id: "cal-personal",
    name: "Personal",
    description: "Personal events and reminders",
    backgroundColor: "#f59e0b",
  },
  {
    id: "cal-family",
    name: "Family",
    description: "Shared with partner and family",
    backgroundColor: "#ef4444",
  },
];

// ---------------------------------------------------------------------------
// Todos
// ---------------------------------------------------------------------------

const FIXTURE_USER_ID = "user-fixture";
const FIXTURE_CREATED_AT = "2026-04-15T09:00:00Z";

/** A stored todo as the API returns it; each fixture overrides only what it shows. */
function fixtureTodo(
  todo: Pick<TodoResponse, "id" | "title" | "completed" | "priority"> &
    Partial<TodoResponse>,
): TodoResponse {
  return {
    completed_at: null,
    created_at: FIXTURE_CREATED_AT,
    delivery: "now",
    description: null,
    due_date: null,
    due_date_timezone: null,
    expires_at: null,
    gaia_retry_count: 0,
    labels: [],
    parent_todo_id: null,
    pending_approval: null,
    project_id: null,
    reads_only_from_apps: false,
    recurrence: null,
    references: [],
    scheduled_at: null,
    sub_todo_count: 0,
    subtasks: [],
    trigger_subscriptions: [],
    updated_at: FIXTURE_CREATED_AT,
    user_id: FIXTURE_USER_ID,
    vfs_path: null,
    workflow_categories: [],
    workflow_id: null,
    ...todo,
  };
}

const todoFixture: TodoToolData = {
  action: "list",
  message: "Here are your active todos",
  stats: {
    total: 18,
    completed: 7,
    pending: 11,
    overdue: 2,
  },
  counts: {
    inbox: 3,
    today: 4,
    upcoming: 5,
    overdue: 2,
    completed: 7,
  },
  summary: null,
  project_completion: { "proj-1": 40, "proj-2": 25 },
  projects: [
    {
      id: "proj-1",
      user_id: FIXTURE_USER_ID,
      name: "Mobile parity",
      color: "#00bbff",
      todo_count: 8,
      created_at: FIXTURE_CREATED_AT,
      updated_at: FIXTURE_CREATED_AT,
    },
    {
      id: "proj-2",
      user_id: FIXTURE_USER_ID,
      name: "Personal",
      color: "#f59e0b",
      todo_count: 4,
      created_at: FIXTURE_CREATED_AT,
      updated_at: FIXTURE_CREATED_AT,
    },
  ],
  todos: [
    fixtureTodo({
      id: "todo-1",
      title: "Ship mobile tool gallery",
      description:
        "Gallery page at /dev/tool-gallery rendering every tool card with shared fixtures.",
      completed: false,
      priority: "high",
      labels: ["mobile", "chat"],
      due_date: "2026-04-17",
      project_id: "proj-1",
      subtasks: [
        {
          id: "s1",
          title: "Fixtures in @gaia/shared",
          completed: true,
          created_at: FIXTURE_CREATED_AT,
        },
        {
          id: "s2",
          title: "Web gallery page",
          completed: true,
          created_at: FIXTURE_CREATED_AT,
        },
        {
          id: "s3",
          title: "Mobile gallery page",
          completed: false,
          created_at: FIXTURE_CREATED_AT,
        },
        {
          id: "s4",
          title: "Screenshot diff pass",
          completed: false,
          created_at: FIXTURE_CREATED_AT,
        },
      ],
    }),
    fixtureTodo({
      id: "todo-2",
      title: "Migrate mobile chat storage to SQLite",
      description:
        "Replace AsyncStorage with op-sqlite + Drizzle. Mirror web's Dexie schema.",
      completed: false,
      priority: "medium",
      labels: ["mobile", "infra"],
      due_date: "2026-04-22",
      project_id: "proj-1",
    }),
    fixtureTodo({
      id: "todo-3",
      title: "Book flights for team offsite",
      completed: false,
      priority: "low",
      labels: ["travel"],
      project_id: "proj-2",
    }),
    fixtureTodo({
      id: "todo-4",
      title: "Refill espresso beans",
      completed: true,
      priority: "none",
      project_id: "proj-2",
    }),
  ],
};

const todoProgressFixture: TodoProgressData = {
  plan: {
    source: "agent",
    todos: [
      { id: "1", content: "Read shared chat types", status: "completed" },
      {
        id: "2",
        content: "Build web gallery page",
        status: "in_progress",
      },
      { id: "3", content: "Build mobile gallery page", status: "pending" },
      { id: "4", content: "Screenshot diff pass", status: "pending" },
    ],
  },
};

// ---------------------------------------------------------------------------
// Documents / Code / Artifacts
// ---------------------------------------------------------------------------

const googleDocsFixture: GoogleDocsData = {
  action: "create",
  message: "Created a new Google Doc: Mobile Chat Parity Plan",
  document: {
    id: "1abcXYZ",
    title: "Mobile Chat Parity Plan",
    url: "https://docs.google.com/document/d/1abcXYZ/edit",
    created_time: "2026-04-17T10:00:00Z",
    modified_time: "2026-04-17T10:05:00Z",
    type: "document",
  },
};

const codeFixture: CodeData = {
  language: "python",
  status: "completed",
  code: `import numpy as np
import matplotlib.pyplot as plt

data = np.random.normal(0, 1, 1000)
plt.hist(data, bins=40, color="#00bbff")
plt.title("Sample distribution")
plt.show()

print(f"mean={data.mean():.3f} std={data.std():.3f}")`,
  output: {
    stdout: "mean=0.012 std=1.003\n",
    stderr: "",
    results: [],
    error: null,
  },
  charts: [
    {
      id: "chart-1",
      url: CHART_PICTURE,
      text: "Sample distribution",
      type: "bar",
      title: "Sample distribution",
      chart_data: {
        type: "bar",
        title: "Sample distribution",
        x_label: "Bucket",
        y_label: "Count",
        elements: [
          { label: "-3σ", value: 4, group: "dist" },
          { label: "-2σ", value: 32, group: "dist" },
          { label: "-1σ", value: 178, group: "dist" },
          { label: "0", value: 402, group: "dist" },
          { label: "1σ", value: 254, group: "dist" },
          { label: "2σ", value: 110, group: "dist" },
          { label: "3σ", value: 20, group: "dist" },
        ],
      },
    },
  ],
};

const artifactFixture: ToolPayloadMap["artifact_data"] = {
  event: "upsert",
  session_id: "conv-fixture",
  path: "/artifacts/gaia/mobile-parity-plan.pdf",
  content_type: "application/pdf",
  size_bytes: 382_104,
  mtime: 1713369600,
};

// ---------------------------------------------------------------------------
// Twitter
// ---------------------------------------------------------------------------

const twitterUser: TwitterUserData = {
  id: "u1",
  username: "dan_abramov",
  name: "Dan Abramov",
  description: "Working on React.",
  verified: true,
  profile_image_url: "https://pbs.twimg.com/profile_images/default.jpg",
  public_metrics: {
    followers_count: 445_000,
    following_count: 512,
    tweet_count: 18_220,
    listed_count: 4_200,
  },
  created_at: "2008-03-01T00:00:00Z",
  location: "London",
  url: "https://overreacted.io",
};

const twitterSearchFixture: TwitterSearchData = {
  result_count: 3,
  next_token: null,
  tweets: [
    {
      id: "t1",
      text: "RN 0.77 Bridgeless is genuinely wild — we dropped ~30% JS frame time in our iMessage clone.",
      created_at: "2026-04-17T09:12:00Z",
      conversation_id: "t1",
      author: twitterUser,
      public_metrics: {
        like_count: 1_240,
        retweet_count: 88,
        reply_count: 42,
        quote_count: 9,
      },
    },
    {
      id: "t2",
      text: "Shoutout to the GAIA team — the mobile chat rewrite is pristine.",
      created_at: "2026-04-17T08:02:00Z",
      conversation_id: "t2",
      author: {
        ...twitterUser,
        id: "u2",
        username: "satyanadella",
        name: "Satya Nadella",
        description: "Chairman and CEO at Microsoft.",
      },
      public_metrics: {
        like_count: 9_100,
        retweet_count: 420,
        reply_count: 188,
      },
    },
  ],
};

const twitterUsersFixture: TwitterUserData[] = [twitterUser];

// ---------------------------------------------------------------------------
// Reddit
// ---------------------------------------------------------------------------

const redditFixture: RedditData = {
  type: "search",
  posts: [
    {
      id: "p1",
      title:
        "What's the best way to structure a React Native monorepo in 2026?",
      author: "dev_curious",
      subreddit: "reactnative",
      score: 412,
      num_comments: 88,
      created_utc: 1713369600,
      permalink: "/r/reactnative/comments/p1",
      url: "https://www.reddit.com/r/reactnative/comments/p1",
      selftext:
        "We're rebuilding our app and considering Nx vs pnpm workspaces. What's working for you?",
    },
    {
      id: "p2",
      title: "Anyone tried op-sqlite + Drizzle yet?",
      author: "ts_fan",
      subreddit: "reactnative",
      score: 188,
      num_comments: 34,
      created_utc: 1713283200,
      permalink: "/r/reactnative/comments/p2",
      url: "https://www.reddit.com/r/reactnative/comments/p2",
      selftext: "",
    },
  ],
};

// ---------------------------------------------------------------------------
// Integrations
// ---------------------------------------------------------------------------

const integrationConnectionFixture: ToolPayloadMap["integration_connection_required"] =
  {
    integration_id: "googlecalendar",
    integration_name: "Google Calendar",
    expired: false,
    add_account: false,
    connected_accounts: [],
    reconnect_account: null,
  };

const integrationListFixture: ToolPayloadMap["integration_list_data"] = {
  suggested: [
    {
      id: "gmail",
      name: "Gmail",
      slug: "gmail",
      description: "Read and send email on your behalf.",
      category: "communication",
      iconUrl: null,
      authType: "oauth",
      relevanceScore: 0.9,
    },
    {
      id: "linear",
      name: "Linear",
      slug: "linear",
      description: "Create issues and track work.",
      category: "productivity",
      iconUrl: null,
      authType: "oauth",
      relevanceScore: 0.9,
    },
    {
      id: "notion",
      name: "Notion",
      slug: "notion",
      description: "Read and update your Notion workspace.",
      category: "productivity",
      iconUrl: null,
      authType: "oauth",
      relevanceScore: 0.9,
    },
  ],
};

// ---------------------------------------------------------------------------
// Workflows
// ---------------------------------------------------------------------------

const workflowDraftFixture: WorkflowDraftData = {
  suggested_title: "Weekday morning brief",
  suggested_description:
    "Every weekday at 8am, summarize today's calendar, top emails, and overdue todos.",
  prompt:
    "Give me a morning brief: today's calendar, the 3 most important unread emails, and any overdue tasks.",
  trigger_type: "schedule",
  trigger_slug: null,
  cron_expression: "0 8 * * 1-5",
  integration_ids: [],
  delivery: "brief",
  runs_only_when: null,
  direct_create: false,
};

const workflowCreatedFixture: WorkflowCreatedData = {
  id: "wf-001",
  title: "Weekday morning brief",
  description: "Every weekday at 8am, summarize today's calendar and tasks.",
  trigger_config: {
    type: "schedule",
    cron_expression: "0 8 * * 1-5",
    timezone: null,
    trigger_name: null,
  },
  integration_ids: [],
  activated: true,
};

// ---------------------------------------------------------------------------
// Misc
// ---------------------------------------------------------------------------

const supportTicketFixture: ToolPayloadMap["support_ticket_data"] = [
  {
    type: "support",
    title: "Can't connect Notion integration",
    description:
      "OAuth flow returns a 500 after clicking Authorize. Repro on iOS + Android.",
    user_name: "Sarah Chen",
    user_email: "sarah@example.com",
  },
];

const notificationFixture: ToolPayloadMap["notification_data"] = {
  notifications: [
    {
      id: "n1",
      user_id: "user-fixture",
      type: "success",
      source: "workflow_completed",
      status: "delivered",
      created_at: "2026-04-17T10:05:00Z",
      content: {
        title: "Weekly report finished",
        body: "Your workflow sent the report to 4 people.",
      },
    },
    {
      id: "n2",
      user_id: "user-fixture",
      type: "warning",
      source: "integration_expired",
      status: "read",
      created_at: "2026-04-17T09:47:00Z",
      read_at: "2026-04-17T09:50:00Z",
      content: {
        title: "Reconnect Notion",
        body: "Notion signed GAIA out, so 2 workflows are paused.",
        actions: [
          {
            id: "reconnect",
            label: "Reconnect",
            type: "redirect",
            style: "primary",
            requires_confirmation: false,
            executed: false,
            disabled: false,
            config: { redirect: { url: "/integrations?id=notion" } },
          },
        ],
      },
    },
  ],
};

const sendNotificationFixture: ToolPayloadMap["send_notification_data"] = {
  success: true,
  notification_id: "notif-7f3a",
  title: "GAIA",
  message: "Your weekly review is ready — 3 items need your attention.",
  notification_type: "success",
  status: "delivered",
  delivered_channels: ["inapp", "whatsapp", "telegram"],
};

const rateLimitFixture: RateLimitData = {
  feature: "Deep research",
  plan_required: "Pro",
  reset_time: "2026-04-17T18:00:00Z",
  current_plan: "free",
  message: null,
};

const memoryBase = {
  category_path: "",
  created_at: "2026-04-10T09:00:00Z",
  entities: [],
  forget_after: null,
  forget_reason: null,
  importance: 0.6,
  is_forgotten: false,
  is_latest: true,
  kind: "fact",
  mentioned_at: null,
  occurred_end: null,
  occurred_start: null,
  parent_id: null,
  previous_content: null,
  relation_type: null,
  root_id: null,
  source_conversation_id: null,
  source_type: "conversation",
  updated_at: null,
  version: 1,
} as const;

const memoryFixture: ToolPayloadMap["memory_data"] = {
  action: "search",
  query: "work preferences",
  folder: null,
  message: "Found 2 memories",
  memories: [
    {
      ...memoryBase,
      entities: [],
      id: "mem-1",
      category_path: "work/preferences",
      content: "Prefers meetings after 11am and keeps Fridays free.",
      relevance_score: 0.91,
    },
    {
      ...memoryBase,
      entities: [{ id: "e1", name: "Sarah", entity_type: "person" }],
      id: "mem-2",
      category_path: "work/people",
      content: "Sarah runs the design reviews.",
      relevance_score: 0.82,
    },
  ],
};

const mcpAppFixture: MCPAppData = {
  tool_call_id: "mcp-1",
  tool_name: "stripe.get_subscription",
  server_url: "https://mcp.stripe.com",
  resource_uri: "stripe://subscription/sub_123",
  html_content:
    '<div style="padding:16px;color:#e5e7eb;background:#18181b;border-radius:12px"><strong>Active subscription</strong><p>$29/mo · renews Apr 28</p></div>',
  csp: null,
  permissions: null,
  tool_result: null,
  tool_arguments: {},
};

const toolCallsFixture: ToolCallEntry[] = [
  {
    tool_name: "calendar.fetch_events",
    tool_category: "calendar",
    message: "Fetched 4 events for today",
    integration_name: "Google Calendar",
    icon_url: null,
    inputs: {},
    show_category: true,
    tool_call_id: "call-1",
  },
  {
    tool_name: "mail.get_inbox",
    tool_category: "email",
    message: "Pulled latest 3 unread emails",
    integration_name: "Gmail",
    icon_url: null,
    inputs: {},
    show_category: true,
    tool_call_id: "call-2",
  },
  {
    tool_name: "bash",
    tool_category: "executor",
    message: "Running a command",
    integration_name: null,
    icon_url: null,
    inputs: { command: "cd app && npm install" },
    show_category: false,
    tool_call_id: "call-3",
    output: "exit_code: 0\n\nstdout:\nadded 214 packages",
    exit_code: 0,
  },
  {
    tool_name: "bash",
    tool_category: "executor",
    message: "Running a command",
    integration_name: null,
    icon_url: null,
    inputs: { command: "python scripts/report.py --month 2026-11" },
    show_category: false,
    tool_call_id: "call-4",
    output: "exit_code: 0\n\nstdout:\nreport written",
    exit_code: 0,
  },
  {
    tool_name: "bash",
    tool_category: "executor",
    message: "Running a command",
    integration_name: null,
    icon_url: null,
    inputs: { command: "git status" },
    show_category: false,
    tool_call_id: "call-5",
    output: "exit_code: 0\n\nstdout:\nOn branch master",
    exit_code: 0,
  },
  {
    tool_name: "bash",
    tool_category: "executor",
    message: "Running a command",
    integration_name: null,
    icon_url: null,
    inputs: { command: "frobnicate --now" },
    show_category: false,
    tool_call_id: "call-6",
    output: "exit_code: 0\n\nstdout:\ndone",
    exit_code: 0,
  },
  {
    tool_name: "bash",
    tool_category: "executor",
    message: "Running a command",
    integration_name: null,
    icon_url: null,
    inputs: { command: "cd app && npm test" },
    show_category: false,
    tool_call_id: "call-7",
    output:
      "exit_code: 1\n\nstdout:\nRunning 12 tests\n\nstderr:\nTypeError: cannot read properties of undefined\n    at parse (src/parse.ts:14)",
    exit_code: 1,
    failed: true,
  },
  {
    tool_name: "bash",
    tool_category: "executor",
    message: "Running a command",
    integration_name: null,
    icon_url: null,
    inputs: { command: "cd app && npm test" },
    show_category: false,
    tool_call_id: "call-8",
  },
];

const approvalFixture: ToolPayloadMap["approval_request"] = {
  approval_id: "approval-1",
  tool_call_id: "call-approval-1",
  gated_tool_name: "GMAIL_SEND_EMAIL",
  integration_name: "gmail",
  status: "waiting",
  outcome: null,
  feedback: null,
  auto_reason: null,
  args_preview: { to: "sarah@example.com", subject: "Friday review" },
  description: {
    action: "Send",
    headline: "Send an email to sarah@example.com",
    details: [
      { label: "To", value: "sarah@example.com" },
      { label: "Subject", value: "Friday review" },
      {
        label: "Message",
        value: "Hi Sarah, can we move the review to 3pm on Friday?",
        expandable: true,
      },
    ],
  },
};

const calendarOptionsFixture: ToolPayloadMap["calendar_options"] = [
  {
    summary: "Design review",
    description: "Walk through the new onboarding.",
    is_all_day: false,
    start: "2026-04-20T15:00:00Z",
    end: "2026-04-20T15:45:00Z",
    calendar_name: "Work",
    background_color: "#4285f4",
  },
];

const connectOptionsFixture: ToolPayloadMap["connect_options"] = {
  options: [
    {
      label: "Connect Gmail",
      href: "/integrations?id=gmail",
      integration_id: "gmail",
    },
    {
      label: "See all integrations",
      href: "/integrations",
      integration_id: null,
    },
  ],
};

const deviceOnboardingFixture: ToolPayloadMap["device_onboarding_required"] = {
  message: "Connect your computer so GAIA can work with files on it.",
  install_commands: {
    npm: "npm install -g @heygaia/cli",
    pnpm: "pnpm add -g @heygaia/cli",
    bun: "bun add -g @heygaia/cli",
  },
  pair_command: "gaia bridge pair",
  up_command: "gaia bridge up",
  docs_url: "https://docs.heygaia.io",
};

const deviceApprovalFixture: ToolPayloadMap["device_approval_required"] = {
  code: "K7QF-2M9X",
  message: "A computer is asking to connect to your account.",
  approve_url: "/settings/devices?code=K7QF-2M9X",
};

const screenshotFixture: ToolPayloadMap["screenshot_data"] = {
  thumbnail:
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAUCAIAAABj86gYAAAAIElEQVR42mMwdgylKWIYtWDUglELRi0YtWDUglELiEEAIyT2kMqA5WwAAAAASUVORK5CYII=",
  width: 1440,
  height: 900,
};

const artifactDoneFixture: ToolPayloadMap["artifact_done"] = {
  artifact_id: "artifact-1",
  kind: "dashboard",
  status: "ready",
  stream_id: "stream-1",
  title: "Atlas launch week dashboard",
};

const briefingFixture: ToolPayloadMap["briefing_data"] = {
  briefing_id: "briefing-1",
  date: "2026-12-14",
  edition: null,
  edition_name: null,
  headline: "Three meetings before lunch, and the lease needs your signature",
  kind: "daily",
  needs_you_count: 2,
  stamp_city_name: "San Francisco",
};

const browserTaskFixture: ToolPayloadMap["browser_task_data"] = {
  kind: "result",
  status: "completed",
  success: true,
  summary: "Booked a table for two at 8pm on Friday.",
  steps: 7,
};

// ---------------------------------------------------------------------------
// Registry
// ---------------------------------------------------------------------------

/**
 * Display metadata for a fixture — used by gallery pages to render section
 * headers alongside the actual tool card.
 */
export type ToolFixture = {
  [Name in keyof ToolPayloadMap]: {
    toolName: Name;
    label: string;
    description: string;
    data: ToolPayloadMap[Name];
  };
}[keyof ToolPayloadMap];

export const TOOL_FIXTURES: readonly ToolFixture[] = [
  {
    toolName: "weather_data",
    label: "Weather",
    description:
      "Rich forecast with hero temp, stats, sunrise/sunset, and 5-day outlook.",
    data: weatherFixture,
  },
  {
    toolName: "search_results",
    label: "Search",
    description: "Web + images + news tabs with query summary.",
    data: searchResultsFixture,
  },
  {
    toolName: "deep_research_results",
    label: "Deep research",
    description: "Multi-source research summary with citations.",
    data: deepResearchFixture,
  },
  {
    toolName: "email_fetch_data",
    label: "Email inbox",
    description: "List of fetched emails with unread indicators.",
    data: emailFetchFixture,
  },
  {
    toolName: "email_thread_data",
    label: "Email thread",
    description: "Expandable thread with multiple messages.",
    data: emailThreadFixture,
  },
  {
    toolName: "email_compose_data",
    label: "Email compose",
    description: "Draft preview before sending.",
    data: emailComposeFixture,
  },
  {
    toolName: "email_sent_data",
    label: "Email sent",
    description: "Confirmation after a successful send.",
    data: emailSentFixture,
  },
  {
    toolName: "contacts_data",
    label: "Contacts",
    description: "Address-book lookup result.",
    data: contactsFixture,
  },
  {
    toolName: "people_search_data",
    label: "People search",
    description: "Enriched person profiles with org and role.",
    data: peopleSearchFixture,
  },
  {
    toolName: "calendar_delete_options",
    label: "Calendar delete",
    description: "Preview of event(s) about to be deleted.",
    data: calendarDeleteFixture,
  },
  {
    toolName: "calendar_edit_options",
    label: "Calendar edit",
    description: "Before/after comparison for a calendar edit.",
    data: calendarEditFixture,
  },
  {
    toolName: "calendar_fetch_data",
    label: "Calendar fetch",
    description: "Events grouped by date.",
    data: calendarFetchFixture,
  },
  {
    toolName: "calendar_list_fetch_data",
    label: "Calendar list",
    description: "User's calendars with colors.",
    data: calendarListFixture,
  },
  {
    toolName: "todo_data",
    label: "Todos",
    description: "Todo list with priorities, projects, stats, and subtasks.",
    data: todoFixture,
  },
  {
    toolName: "todo_progress",
    label: "Todo progress (agent plan)",
    description: "Live agent task plan with pending / in-progress / complete.",
    data: todoProgressFixture,
  },
  {
    toolName: "google_docs_data",
    label: "Google Docs",
    description: "Newly created or referenced Google Doc.",
    data: googleDocsFixture,
  },
  {
    toolName: "code_data",
    label: "Code execution",
    description: "Code, stdout, and generated chart artifact.",
    data: codeFixture,
  },
  {
    toolName: "artifact_data",
    label: "Artifacts",
    description: "Generated files available for download.",
    data: artifactFixture,
  },
  {
    toolName: "twitter_search_data",
    label: "Twitter search",
    description: "Search results as tweet cards.",
    data: twitterSearchFixture,
  },
  {
    toolName: "twitter_user_data",
    label: "Twitter users",
    description: "User profile cards with metrics.",
    data: twitterUsersFixture,
  },
  {
    toolName: "reddit_data",
    label: "Reddit search",
    description: "Reddit post results grouped by type.",
    data: redditFixture,
  },
  {
    toolName: "integration_connection_required",
    label: "Integration prompt",
    description: "Prompt to connect a missing integration.",
    data: integrationConnectionFixture,
  },
  {
    toolName: "integration_list_data",
    label: "Integration suggestions",
    description: "Suggested integrations based on usage.",
    data: integrationListFixture,
  },
  {
    toolName: "workflow_draft",
    label: "Workflow draft",
    description: "Proposed workflow awaiting user confirmation.",
    data: workflowDraftFixture,
  },
  {
    toolName: "workflow_created",
    label: "Workflow created",
    description: "Confirmation that a workflow was saved.",
    data: workflowCreatedFixture,
  },
  {
    toolName: "support_ticket_data",
    label: "Support ticket",
    description: "Created or updated support ticket.",
    data: supportTicketFixture,
  },
  {
    toolName: "notification_data",
    label: "Notifications",
    description: "List of recent user notifications.",
    data: notificationFixture,
  },
  {
    toolName: "send_notification_data",
    label: "Notification sent",
    description: "Confirmation that a proactive notification was delivered.",
    data: sendNotificationFixture,
  },
  {
    toolName: "rate_limit_data",
    label: "Rate limit",
    description: "Feature-gated rate-limit error with reset time.",
    data: rateLimitFixture,
  },
  {
    toolName: "memory_data",
    label: "Memory",
    description: "Semantic memory lookup results.",
    data: memoryFixture,
  },
  {
    toolName: "mcp_app",
    label: "MCP app",
    description: "Embedded HTML UI from an MCP server.",
    data: mcpAppFixture,
  },
  {
    toolName: "tool_calls_data",
    label: "Tool calls log",
    description: "Compact log of which tools the agent called.",
    data: toolCallsFixture,
  },
  {
    toolName: "approval_request",
    label: "Approval",
    description: "An action waiting for the user's yes.",
    data: approvalFixture,
  },
  {
    toolName: "calendar_options",
    label: "New events",
    description: "Events a stored chat drafted for the calendar.",
    data: calendarOptionsFixture,
  },
  {
    toolName: "connect_options",
    label: "Connect options",
    description: "Links offered in place of a missing integration.",
    data: connectOptionsFixture,
  },
  {
    toolName: "device_onboarding_required",
    label: "Connect a computer",
    description: "Commands that pair the user's computer.",
    data: deviceOnboardingFixture,
  },
  {
    toolName: "device_approval_required",
    label: "Approve a computer",
    description: "A pairing code waiting for approval.",
    data: deviceApprovalFixture,
  },
  {
    toolName: "screenshot_data",
    label: "Screen capture",
    description: "What GAIA saw on the desktop.",
    data: screenshotFixture,
  },
  {
    toolName: "artifact_done",
    label: "Artifact",
    description: "A finished dashboard, report or plan.",
    data: artifactDoneFixture,
  },
  {
    toolName: "briefing_data",
    label: "Briefing",
    description: "The morning brief, folded until opened.",
    data: briefingFixture,
  },
  {
    toolName: "browser_task_data",
    label: "Browser task",
    description: "What GAIA did in a browser.",
    data: browserTaskFixture,
  },
];

export function getFixture(
  toolName: ToolFixture["toolName"],
): ToolFixture | undefined {
  return TOOL_FIXTURES.find((fixture) => fixture.toolName === toolName);
}

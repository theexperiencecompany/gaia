/**
 * Deterministic demo data for the Effect UI app routes.
 *
 * `seed-demo.mjs` turns this manifest into live rows through the public API
 * (projects, todos, workflows, conversations, pins) plus the dev-only
 * notification and holo-card hooks. A harness can import the same manifest to
 * know what each route should show.
 *
 * Everything is derived from one `now`, so a run at 09:00 and a run at 09:05
 * produce the same relative days ("today", "tomorrow", "overdue") and the
 * screenshot is stable.
 */

/** Marks every seeded todo so a rerun deletes only its own rows. */
export const DEMO_MARKER = "demo-seed";

export const DEMO_PROJECTS = [
  {
    key: "launch",
    name: "Launch · GAIA",
    description: "Work that ships the Effect UI migration.",
    color: "#00bbff",
  },
  {
    key: "home",
    name: "Home · Studio",
    description: "Errands and personal admin.",
    color: "#a855f7",
  },
];

export const DEMO_WORKFLOWS = [
  {
    key: "morning",
    title: "Demo · Morning brief",
    description: "Mail, calendar, and open tasks in one short brief.",
    prompt: "Build a short morning brief from today's mail, calendar, and tasks.",
    steps: [
      { title: "Scan unread mail", category: "gmail", description: "Find mail that needs a reply." },
      { title: "Check today's calendar", category: "calendar", description: "List the day's events." },
      { title: "List open tasks", category: "todos", description: "Show today's open todos." },
      { title: "Post the brief", category: "notion", description: "Write the brief to Notion." },
    ],
  },
  {
    key: "review",
    title: "Demo · Weekly review",
    description: "Collect the week's notes and write a review.",
    prompt: "Collect the week's notes and write a short review.",
    steps: [
      { title: "Collect notes", category: "general", description: "Gather the week's notes." },
      { title: "Write the review", category: "general", description: "Write the review." },
    ],
  },
];

export const DEMO_CONVERSATIONS = [
  {
    key: "planning",
    description: "Demo · Launch planning",
    starred: true,
    unread: true,
    pinnedMessage: 1,
    messages: [
      {
        type: "user",
        text: "What has to land before we call the Effect UI migration done?",
        minutesAgo: 180,
      },
      {
        type: "bot",
        text: "Three things: the todos count bridge, the project route fixture, and a demo seed that every app route can render from.",
        minutesAgo: 178,
      },
      {
        type: "user",
        text: "Good. Put the count bridge first because the header is the only pixel gap left on /todos/completed.",
        minutesAgo: 170,
      },
      {
        type: "bot",
        text: "Agreed. I will publish the list summary from the Effect page and let the React header read it through one shared rule.",
        minutesAgo: 168,
      },
    ],
  },
  {
    key: "research",
    description: "Demo · Competitor research",
    starred: false,
    unread: true,
    pinnedMessage: 2,
    messages: [
      {
        type: "user",
        text: "Compare the three closest assistants on workflow depth.",
        minutesAgo: 1440,
      },
      {
        type: "bot",
        text: "I compared triggers, approval flows, and run history. GAIA is the only one that exposes a tracked task's run log inside the task itself.",
        minutesAgo: 1438,
      },
      {
        type: "user",
        text: "Keep that summary pinned for the launch page.",
        minutesAgo: 1430,
      },
    ],
  },
  {
    key: "inbox",
    description: "Demo · Inbox triage",
    starred: false,
    unread: false,
    messages: [
      { type: "user", text: "Triage my inbox.", minutesAgo: 4320 },
      {
        type: "bot",
        text: "I archived two newsletters, drafted one reply, and left the contract for you.",
        minutesAgo: 4318,
      },
    ],
  },
];

const TODO_STATES = [
  {
    key: "overdue-urgent",
    title: "Demo · Send the launch brief",
    description: "The row on the left has every chip: overdue due date, labels, priority, and a project.",
    priority: "high",
    labels: ["work", "urgent"],
    projectKey: "launch",
    due: { days: -1, hour: 9 },
  },
  {
    key: "today-work",
    title: "Demo · Review the pricing copy",
    description: "Due today, with a two-step checklist.",
    priority: "medium",
    labels: ["work"],
    projectKey: "launch",
    due: { days: 0, hour: 12 },
    subtasks: [
      { title: "Check the hero", completed: true },
      { title: "Fix the FAQ", completed: false },
    ],
  },
  {
    key: "tomorrow-personal",
    title: "Demo · Book the dentist",
    description: null,
    priority: "low",
    labels: ["personal"],
    projectKey: "home",
    due: { days: 1, hour: 9 },
    scheduled: { days: 1, hour: 8, minute: 30 },
  },
  {
    key: "upcoming-none",
    title: "Demo · Plan the studio offsite",
    description: "No priority and no labels, so only the date chip renders.",
    priority: "none",
    labels: [],
    projectKey: "home",
    due: { days: 3, hour: 12 },
  },
  {
    key: "expiring",
    title: "Demo · Renew the domain",
    description: "The relevance window closes in two days.",
    priority: "high",
    labels: ["urgent"],
    projectKey: "launch",
    due: { days: 20, hour: 12 },
    expires: { days: 2, hour: 18 },
  },
  {
    key: "tracked",
    title: "Demo · Track competitor launches",
    description: "A tracked task keeps its run state in the workspace.",
    priority: "medium",
    labels: ["work"],
    projectKey: "launch",
    vfsPath: "/demo/competitors",
    due: { days: 2, hour: 12 },
  },
  {
    key: "workflow",
    title: "Demo · Run the morning brief",
    description: "Linked to a workflow, so its step categories fan out as icons.",
    priority: "none",
    labels: ["work"],
    projectKey: "launch",
    workflowKey: "morning",
    due: { days: 1, hour: 12 },
  },
  {
    key: "link",
    title: "Demo · Read https://heygaia.io/blog/desktop",
    description: null,
    priority: "none",
    labels: [],
    projectKey: null,
  },
  {
    key: "long-title",
    title:
      "Demo · Prepare the quarterly planning deck with pricing, roadmap, and hiring notes",
    description: "A title long enough to hit the two-line clamp.",
    priority: "low",
    labels: ["work"],
    projectKey: "launch",
    due: { days: 4, hour: 12 },
  },
  {
    key: "inbox",
    title: "Demo · Reply to the design review",
    description: "No project, so it lives in the Inbox.",
    priority: "medium",
    labels: ["work"],
    projectKey: null,
    due: { days: 0, hour: 15 },
    subtasks: [
      { title: "Read the notes", completed: true },
      { title: "Answer the two questions", completed: true },
      { title: "Ask for a second pass", completed: false },
    ],
  },
  {
    key: "completed-high",
    title: "Demo · Ship the release notes",
    priority: "high",
    labels: ["work"],
    projectKey: "launch",
    due: { days: -1, hour: 16 },
    completed: true,
  },
  {
    key: "completed-medium",
    title: "Demo · Close the sprint board",
    priority: "medium",
    labels: ["work"],
    projectKey: "launch",
    completed: true,
  },
  {
    key: "completed-low",
    title: "Demo · Archive the old screenshots",
    priority: "low",
    labels: ["personal"],
    projectKey: "home",
    completed: true,
  },
  {
    key: "completed-none",
    title: "Demo · Tidy the reading list",
    priority: "none",
    labels: [],
    projectKey: null,
    completed: true,
  },
];

const NOTIFICATION_STATES = [
  {
    key: "workflow-completed",
    title: "Morning brief finished",
    body: "The morning brief workflow completed with 4 steps.",
    source: "workflow_completed",
    type: "success",
    priority: 2,
    minutesAgo: 30,
  },
  {
    key: "workflow-failed",
    title: "Weekly review needs attention",
    body: "The weekly review stopped before its last step. Open the run to see the log.",
    source: "workflow_failed",
    type: "error",
    priority: 1,
    minutesAgo: 120,
  },
  {
    key: "todo-reminder",
    title: "Launch brief is due",
    body: "The launch brief was due yesterday and is still open.",
    source: "ai_reminder",
    type: "warning",
    priority: 2,
    minutesAgo: 300,
  },
  {
    key: "usage-limit",
    title: "You are close to today's limit",
    body: "You used 80% of today's chat allowance. It resets at midnight UTC.",
    source: "usage_limit",
    type: "warning",
    priority: 3,
    minutesAgo: 1500,
  },
  {
    key: "integration-expired",
    title: "Notion needs to be reconnected",
    body: "The Notion connection expired. Reconnect it to keep the morning brief writing its page.",
    source: "integration_expired",
    type: "info",
    priority: 3,
    minutesAgo: 3 * 24 * 60,
    read: true,
  },
  {
    key: "workflows-provisioned",
    title: "Three workflows are ready",
    body: "GAIA added starter workflows for the tools you connected.",
    source: "system_workflows_provisioned",
    type: "success",
    priority: 4,
    minutesAgo: 8 * 24 * 60,
  },
];

const at = (now, { days = 0, hour = 9, minute = 0 }) => {
  const date = new Date(now);
  date.setUTCHours(hour, minute, 0, 0);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString();
};

/**
 * Resolve the manifest against one instant. Pure: the same `now` returns the
 * same manifest, which is what makes the seed and the screenshots repeatable.
 */
export function demoManifest({ now = new Date() } = {}) {
  const projects = DEMO_PROJECTS.map((project) => ({ ...project }));
  const workflows = DEMO_WORKFLOWS.map((workflow) => ({
    ...workflow,
    steps: workflow.steps.map((step) => ({ ...step })),
    activate: workflow.key === "review",
  }));

  const conversations = DEMO_CONVERSATIONS.map((conversation) => ({
    ...conversation,
    messages: conversation.messages.map((message, index) => ({
      ...message,
      messageKey: `${conversation.key}-${index + 1}`,
      date: new Date(now.getTime() - message.minutesAgo * 60_000).toISOString(),
      type: message.type,
      response: message.text,
    })),
  }));

  const todos = TODO_STATES.map((todo) => ({
    ...todo,
    references: [DEMO_MARKER, todo.key],
    due_date: todo.due ? at(now, todo.due) : null,
    scheduled_at: todo.scheduled ? at(now, todo.scheduled) : null,
    expires_at: todo.expires ? at(now, todo.expires) : null,
    completed: todo.completed === true,
  }));

  const notifications = NOTIFICATION_STATES.map((notification) => ({
    key: notification.key,
    title: notification.title,
    body: notification.body,
    source: notification.source,
    type: notification.type,
    priority: notification.priority,
    created_at: new Date(
      now.getTime() - notification.minutesAgo * 60_000,
    ).toISOString(),
    read: notification.read === true,
  }));

  const profile = {
    house: "Bluehaven",
    personality_phrase: "Builder of calm systems",
    user_bio: "Seeds every app route with real data, then checks the pixels.",
    account_number: 42,
    member_since: new Intl.DateTimeFormat("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
      timeZone: "UTC",
    }).format(now),
    overlay_color: "rgba(0, 187, 255, 0.16)",
    overlay_opacity: 40,
  };

  return { now: now.toISOString(), projects, workflows, conversations, todos, notifications, profile };
}

/**
 * Counts the harness can assert per route. `data` names the manifest set that
 * must be non-empty for the route to show real content.
 */
export const DEMO_ROUTES = [
  { path: "/todos", data: ["todos.open"] },
  { path: "/todos/completed", data: ["todos.completed"] },
  { path: "/todos/today", data: ["todos.today"] },
  { path: "/todos/upcoming", data: ["todos.upcoming"] },
  { path: "/todos/priority/high", data: ["todos.high"] },
  { path: "/todos/priority/medium", data: ["todos.medium"] },
  { path: "/todos/priority/low", data: ["todos.low"] },
  { path: "/todos/priority/none", data: ["todos.none"] },
  { path: "/todos/label/work", data: ["todos.label.work"] },
  { path: "/todos/label/urgent", data: ["todos.label.urgent"] },
  { path: "/todos/project/launch", data: ["todos.project.launch"] },
  { path: "/todos/project/home", data: ["todos.project.home"] },
  { path: "/notifications", data: ["notifications"] },
  { path: "/pins", data: ["pins"] },
  { path: "/workflows", data: ["workflows"] },
  { path: "/workflows/morning", data: ["workflows.morning"] },
  { path: "/c", data: ["conversations"] },
  { path: "/c/planning", data: ["conversations.planning"] },
  { path: "/profile", data: ["profile"] },
];

/** The subsets `DEMO_ROUTES` refers to, derived from one manifest. */
export function demoCoverage(manifest) {
  const open = manifest.todos.filter((todo) => !todo.completed);
  const completed = manifest.todos.filter((todo) => todo.completed);
  const today = open.filter(
    (todo) => todo.due_date !== null && todo.due_date.startsWith(new Date(manifest.now).toISOString().slice(0, 10)),
  );
  const upcoming = open.filter((todo) => {
    if (todo.due_date === null) return false;
    const due = Date.parse(todo.due_date);
    const start = Date.parse(manifest.now);
    return due >= start && due <= start + 7 * 24 * 60 * 60 * 1000;
  });

  return {
    "todos.open": open,
    "todos.completed": completed,
    "todos.today": today,
    "todos.upcoming": upcoming,
    "todos.high": open.filter((todo) => todo.priority === "high"),
    "todos.medium": open.filter((todo) => todo.priority === "medium"),
    "todos.low": open.filter((todo) => todo.priority === "low"),
    "todos.none": open.filter((todo) => todo.priority === "none"),
    "todos.label.work": open.filter((todo) => todo.labels.includes("work")),
    "todos.label.urgent": open.filter((todo) => todo.labels.includes("urgent")),
    "todos.project.launch": open.filter((todo) => todo.projectKey === "launch"),
    "todos.project.home": open.filter((todo) => todo.projectKey === "home"),
    notifications: manifest.notifications,
    pins: manifest.conversations.filter(
      (conversation) => conversation.pinnedMessage !== undefined,
    ),
    workflows: manifest.workflows,
    "workflows.morning": manifest.workflows.filter(
      (workflow) => workflow.key === "morning",
    ),
    conversations: manifest.conversations,
    "conversations.planning": manifest.conversations.filter(
      (conversation) => conversation.key === "planning",
    ),
    profile: [manifest.profile],
  };
}

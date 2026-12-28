/** Windows and panels whose button does not say it opens one, beyond those states.json recorded. A new one goes here. */
export const WINDOWS = [
  { page: /^\/workflows$/, open: { role: "button", name: "Create New Workflow", nth: 0 } },
  { page: /^\/todos$/, open: { role: "button", name: "Add Task", nth: 0 } },
  { page: /^\/todos$/, open: { role: "clickable-text", name: "Prepare quarterly roadmap", nth: 0 } },
  { page: /^\/integrations$/, open: { role: "button", name: "Add MCP server", nth: 0 } },
  { page: /^\/integrations$/, open: { role: "clickable-text", name: "GitHub", nth: 0 } },
  { page: /^\/settings\/preferences$/, open: { role: "button", name: "Clear All", nth: 0 } },
  { page: /^\/settings\/memory$/, open: { role: "button", name: "Import memories", nth: 0 } },
  { page: /^\/settings\/account$/, open: { role: "button", name: "Delete account", nth: 0 } },
  { page: /^\/c$/, open: { role: "button", name: "Toggle Sidebar", nth: 0 } },
  { page: /^\/c$/, open: { role: "button", name: "Search", nth: 0 } },
  { page: /^\/c$/, open: { role: "button", name: "Contact Support", nth: 0 } },
];

/** A page that first shows something else (an intro, an empty chat, a still of what will move) is looked at once this is on it. */
export const READY = [
  { page: /^\/(login|login\/return|signup)$/, selector: ".gaia-sign-in.is-alive" },
  { page: /^\/onboarding$/, selector: "text=what do you do for work" },
  { page: /^\/c\/5eed/, selector: ".imessage-bubble" },
];

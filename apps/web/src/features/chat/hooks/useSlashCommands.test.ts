import { describe, expect, it } from "vitest";
import type { ToolInfo } from "@/features/chat/api/toolsApi";
import { searchSlashTools } from "./useSlashCommands";

const TOOLS: ToolInfo[] = [
  {
    name: "GMAIL_SEND_EMAIL",
    category: "gmail",
    display_name: "Gmail",
    icon_url: null,
    locked: false,
    requires_integration: false,
  },
  {
    name: "GOOGLE_CALENDAR_CREATE_EVENT",
    category: "google_calendar",
    display_name: "Google Calendar",
    icon_url: null,
    locked: false,
    requires_integration: false,
  },
  {
    name: "SLACK_POST_MESSAGE",
    category: "slack",
    display_name: "Slack",
    icon_url: null,
    locked: false,
    requires_integration: false,
  },
];

describe("searchSlashTools", () => {
  it("matches exact and multi-token queries", () => {
    const matches = searchSlashTools(TOOLS, "send email");
    expect(matches.map((m) => m.tool.name)).toContain("GMAIL_SEND_EMAIL");
  });

  it("tolerates single-character typos in multi-token queries", () => {
    const matches = searchSlashTools(TOOLS, "send emxil");
    expect(matches.map((m) => m.tool.name)).toContain("GMAIL_SEND_EMAIL");
  });

  it("does not match unrelated queries", () => {
    expect(searchSlashTools(TOOLS, "zzzzzz")).toEqual([]);
  });
});

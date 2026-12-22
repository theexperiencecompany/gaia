import { describe, expect, it } from "vitest";
import type { ToolInfo } from "../api/generated";
import { matchesToolSearch, toolSections } from "./tool-list";

const tool = (
  name: string,
  category: string,
  display_name: string,
  locked = false,
): ToolInfo => ({
  name,
  category,
  display_name,
  locked,
  icon_url: null,
  requires_integration: true,
});

const TOOLS = [
  tool("NOTION_CREATE_PAGE", "notion", "Notion", true),
  tool("GMAIL_SEND_EMAIL", "gmail", "Gmail"),
  tool("CREATE_TODO", "todos", "Todos"),
  tool("GMAIL_CREATE_DRAFT", "gmail", "Gmail"),
];

describe("toolSections", () => {
  it("groups tools by app, usable ones before the apps to connect", () => {
    const sections = toolSections(TOOLS, "");
    expect(
      sections.map(({ app, tools }) => [
        app.display_name,
        app.locked,
        tools.length,
      ]),
    ).toEqual([
      ["Gmail", false, 2],
      ["Todos", false, 1],
      ["Notion", true, 1],
    ]);
  });

  it("keeps only what the search finds, and no empty app", () => {
    const sections = toolSections(TOOLS, " create ");
    expect(
      sections.flatMap(({ tools }) => tools.map(({ name }) => name)),
    ).toEqual(["GMAIL_CREATE_DRAFT", "CREATE_TODO", "NOTION_CREATE_PAGE"]);
  });
});

describe("matchesToolSearch", () => {
  it("finds a tool by the words of its name or by its app", () => {
    expect(matchesToolSearch(TOOLS[1], "send email")).toBe(true);
    expect(matchesToolSearch(TOOLS[1], "GMAIL")).toBe(true);
    expect(matchesToolSearch(TOOLS[1], "notion")).toBe(false);
  });
});

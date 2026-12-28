import { describe, expect, it } from "vitest";
import type { MyIntegrationItem } from "../api/generated";
import {
  byConnectionStateThenName,
  getDisconnectDialogCopy,
  integrationOwnership,
  integrationToolEntries,
  usesBearerAuth,
} from "./index";

const item = (over: Partial<MyIntegrationItem>): MyIntegrationItem => ({
  id: "slack",
  name: "Slack",
  description: "Chat",
  category: "communication",
  source: "platform",
  managedBy: "composio",
  status: "not_connected",
  connectionState: "disconnected",
  connectMethods: [],
  disconnectRemoves: false,
  ...over,
});

describe("integrationToolEntries", () => {
  const tool = (name: string, rule_value?: string) => ({
    name,
    approval_key: name,
    rule_value,
  });

  it("drops the integration's own name and keeps a capital", () => {
    const [entry] = integrationToolEntries([tool("gmailsearch_mail")], "Gmail");
    expect(entry.label).toBe("Search Mail");
  });

  it("names the value a per-value rule covers, and only on the row", () => {
    const [entry] = integrationToolEntries([tool("SLACK_POST", "send")]);
    expect(entry.label).toBe("Slack Post: Send");
    expect(entry.mentionLabel).toBe("Slack Post");
  });

  it("reads an integration's name as plain text, not as a pattern", () => {
    const [entry] = integrationToolEntries([tool("search_c_docs")], "C++ (");
    expect(entry.label).toBe("Search C Docs");
  });
});

it("puts what needs the user first, then connected, then the rest by name", () => {
  const order = [
    item({ id: "zoom", name: "Zoom" }),
    item({ id: "asana", name: "Asana" }),
    item({ id: "gmail", name: "Gmail", connectionState: "connected" }),
    item({ id: "notion", name: "Notion", connectionState: "expired" }),
  ].sort(byConnectionStateThenName);
  expect(order.map(({ id }) => id)).toEqual([
    "notion",
    "gmail",
    "asana",
    "zoom",
  ]);
});

it("asks for a key only where the server needs one", () => {
  expect(usesBearerAuth(item({ authType: "bearer", requiresAuth: true }))).toBe(
    true,
  );
  expect(usesBearerAuth(item({ authType: "bearer" }))).toBe(false);
  expect(usesBearerAuth(item({ authType: "oauth", requiresAuth: true }))).toBe(
    false,
  );
});

it("warns of a permanent delete only for the user's own integration", () => {
  const mine = item({ source: "custom", createdBy: "ada" });
  const { isOwnIntegration } = integrationOwnership(mine, "ada");
  expect(
    getDisconnectDialogCopy("Docs", true, isOwnIntegration, true).message,
  ).toContain("permanently deletes");
  // The marketplace leaves out the maker's id: never the visitor's own, signed in or not.
  for (const visitor of ["bob", undefined])
    expect(
      integrationOwnership(item({ source: "custom", isPublic: true }), visitor),
    ).toEqual({ isOwnIntegration: false, isForkedIntegration: true });
  const added = integrationOwnership(mine, "bob");
  expect(added.isForkedIntegration).toBe(true);
  expect(
    getDisconnectDialogCopy("Docs", true, added.isOwnIntegration, true).message,
  ).toContain("add it again from the marketplace");
});

it("reads a custom integration whose creator the API withheld as someone else's", () => {
  const added = item({ source: "custom", createdBy: undefined });

  expect(integrationOwnership(added, "bob")).toEqual({
    isOwnIntegration: false,
    isForkedIntegration: true,
  });
  expect(integrationOwnership(added, undefined).isOwnIntegration).toBe(false);
});

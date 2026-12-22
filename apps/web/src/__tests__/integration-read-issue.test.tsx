// @vitest-environment jsdom
/**
 * An integration GAIA cannot read shows a short status chip on its row, from the server's
 * read status alone. Fidelity: the real IntegrationSection renders the item; the
 * websocket push that re-reads it after a brief is not run.
 */
import type { MyIntegrationItem } from "@shared/types";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { IntegrationSection } from "@/features/integrations/components/IntegrationSection";

function notion(
  status: MyIntegrationItem["status"],
  readIssue: MyIntegrationItem["readIssue"],
): MyIntegrationItem {
  return {
    id: "notion",
    name: "Notion",
    description: "Docs",
    category: "productivity",
    source: "platform",
    managedBy: "composio",
    status,
    requiresAuth: true,
    isFeatured: false,
    displayPriority: 0,
    available: true,
    toolCount: 0,
    cloneCount: 0,
    readIssue,
    connectionState: status === "connected" ? "connected" : "disconnected",
    connectMethods: [],
    disconnectRemoves: false,
  };
}

function renderRow(item: MyIntegrationItem) {
  return render(
    <IntegrationSection
      title="Connected"
      integrations={[item]}
      onConnect={() => undefined}
    />,
  );
}

describe("an integration's read status chip", () => {
  it("shows a failed read as can't read", () => {
    renderRow(notion("connected", "read_failed"));
    expect(screen.getByText("Can't read")).toBeDefined();
  });

  it("shows a failed connect apart from a failed read", () => {
    renderRow(notion("connected", "connect_failed"));
    expect(screen.getByText("Couldn't connect")).toBeDefined();
  });

  it("shows a dead sign-in as signed out", () => {
    renderRow(notion("expired", null));
    expect(screen.getByText("Signed out")).toBeDefined();
  });

  it("shows no status chip while GAIA reads it", () => {
    renderRow(notion("connected", null));
    expect(
      screen.queryByText(/Can't read|Couldn't connect|Signed out/),
    ).toBeNull();
  });
});

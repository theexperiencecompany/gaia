// @vitest-environment jsdom
/**
 * A connected integration GAIA could not read says so on its row, from the server's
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

describe("a connected integration's read status", () => {
  it("names a failed read on its row", () => {
    renderRow(notion("connected", "read_failed"));
    expect(screen.getByText("GAIA couldn't read it")).toBeDefined();
  });

  it("names a failed connect apart from a failed read", () => {
    renderRow(notion("connected", "connect_failed"));
    expect(screen.getByText("GAIA couldn't connect to it")).toBeDefined();
  });

  it("says nothing while GAIA reads it", () => {
    renderRow(notion("connected", null));
    expect(screen.queryByText(/GAIA couldn't/)).toBeNull();
  });
});

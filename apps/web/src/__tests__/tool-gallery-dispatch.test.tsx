// @vitest-environment jsdom
import { TOOL_FIXTURES } from "@shared/chat/fixtures";
import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import ToolPage from "@/app/[locale]/dev/tool-gallery/[tool]/page.dev";
import { hasToolRenderer } from "@/features/chat/components/bubbles/bot/TextBubble/ToolRenderers";

/**
 * The dev tool gallery routes each fixture to its card.
 */

let routeTool = "";

vi.mock("next/navigation", () => ({
  useParams: () => ({ tool: routeTool }),
}));

vi.mock("@/i18n/navigation", () => ({
  Link: ({ children }: { children: ReactNode }) => <span>{children}</span>,
  usePathname: () => "/dev/tool-gallery",
  useRouter: () => ({ push: vi.fn() }),
}));

// Cards whose whole subtree renders without the app's provider stack.
const SELF_CONTAINED_CARDS = [
  "weather_data",
  "email_fetch_data",
  "reddit_data",
  "tool_calls_data",
];

function renderRoute(toolName: string) {
  routeTool = toolName;
  return render(<ToolPage />);
}

describe("tool gallery dispatch", () => {
  it("has a card for every sample", () => {
    const missing = TOOL_FIXTURES.map(({ toolName }) => toolName).filter(
      (name) => name !== "tool_calls_data" && !hasToolRenderer(name),
    );
    expect(missing).toEqual([]);
  });

  it.each(SELF_CONTAINED_CARDS)("renders the card for %s", (name) => {
    renderRoute(name);
    expect(screen.queryByText(/No web renderer for/)).toBeNull();
    expect(screen.queryByText("Something went wrong!")).toBeNull();
  });

  it("names the route when no fixture matches", () => {
    renderRoute("not_a_tool");
    expect(screen.getByText(/Unknown tool:/).textContent).toBe(
      "Unknown tool: not_a_tool",
    );
  });
});

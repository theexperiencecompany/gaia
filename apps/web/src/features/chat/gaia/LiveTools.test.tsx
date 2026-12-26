// @vitest-environment jsdom
import type { ToolTimeline } from "@shared/api/generated";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LiveTools } from "./LiveTools";

const animate = vi.fn();
beforeEach(() => {
  animate.mockClear();
  Element.prototype.animate = animate;
});
afterEach(cleanup);

const timeline = {
  steps: ["gmail", "slack"].map((app) => ({
    key: app,
    kind: "tool",
    data: {
      tool_name: `${app}_read`,
      tool_category: app,
      message: `Reading ${app}`,
      show_category: true,
      tool_call_id: app,
      output: "Done",
    },
  })),
  cards: [],
  progress: null,
} as unknown as ToolTimeline;

const tools = (isWorking: boolean) => (
  <LiveTools timeline={timeline} isStreaming={false} isWorking={isWorking} />
);
const isOpen = () =>
  screen
    .getByRole("button", { name: /Used 2 tools/ })
    .getAttribute("aria-expanded");

it("stands open while GAIA works, and closes itself with every icon flying onto the pile", () => {
  const { rerender } = render(tools(true));
  expect(isOpen()).toBe("true");
  rerender(tools(false));
  expect(isOpen()).toBe("false");
  expect(animate).toHaveBeenCalledTimes(2);
});

it("stays as the reader left it once they pressed it", () => {
  const { rerender } = render(tools(true));
  fireEvent.click(screen.getByRole("button", { name: /Used 2 tools/ }));
  expect(isOpen()).toBe("false");
  fireEvent.click(screen.getByRole("button", { name: /Used 2 tools/ }));
  rerender(tools(false));
  expect(isOpen()).toBe("true");
});

it("opens closed on a chat that is over", () => {
  render(tools(false));
  expect(isOpen()).toBe("false");
});

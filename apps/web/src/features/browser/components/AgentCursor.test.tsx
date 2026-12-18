// @vitest-environment jsdom
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AgentCursor } from "./AgentCursor";

describe("AgentCursor", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("draws nothing until GAIA has pointed somewhere", () => {
    render(<AgentCursor cursor={null} />);

    expect(screen.queryByTestId("agent-cursor")).toBeNull();
  });

  it("sits at the page fraction GAIA pointed at and pulses once it has clicked", () => {
    const { rerender } = render(
      <AgentCursor cursor={{ x: 0.25, y: 0.5, clicks: 0 }} />,
    );
    const cursor = screen.getByTestId("agent-cursor");

    expect(cursor.style.left).toBe("25%");
    expect(cursor.style.top).toBe("50%");
    expect(screen.queryByTestId("agent-cursor-click")).toBeNull();

    rerender(<AgentCursor cursor={{ x: 0.25, y: 0.5, clicks: 1 }} />);

    expect(screen.getByTestId("agent-cursor-click")).toBeTruthy();
  });

  it("pulses again only for a new click, not when the cursor returns from idle by a move", () => {
    const { rerender } = render(
      <AgentCursor cursor={{ x: 0.1, y: 0.1, clicks: 1 }} />,
    );
    expect(screen.getByTestId("agent-cursor-click")).toBeTruthy();

    act(() => vi.advanceTimersByTime(4500));
    rerender(<AgentCursor cursor={{ x: 0.3, y: 0.3, clicks: 1 }} />);

    expect(screen.getByTestId("agent-cursor")).toBeTruthy();
    expect(screen.queryByTestId("agent-cursor-click")).toBeNull();

    rerender(<AgentCursor cursor={{ x: 0.3, y: 0.3, clicks: 2 }} />);

    expect(screen.getByTestId("agent-cursor-click")).toBeTruthy();
  });

  it("fades away once GAIA stops pointing", () => {
    render(<AgentCursor cursor={{ x: 0.1, y: 0.1, clicks: 0 }} />);

    act(() => vi.advanceTimersByTime(4500));

    expect(screen.queryByTestId("agent-cursor")).toBeNull();
  });
});

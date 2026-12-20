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

  it("sits at the page fraction GAIA pointed at", () => {
    render(
      <AgentCursor cursor={{ x: 0.25, y: 0.5, clicks: 0, pressed: false }} />,
    );
    const cursor = screen.getByTestId("agent-cursor");

    expect(cursor.style.left).toBe("25%");
    expect(cursor.style.top).toBe("50%");
    expect(screen.queryByTestId("agent-cursor-click")).toBeNull();
  });

  it("lets a click ring play out through the release and moves after it, then ends it", () => {
    const { rerender } = render(
      <AgentCursor cursor={{ x: 0.1, y: 0.1, clicks: 1, pressed: true }} />,
    );
    expect(screen.getByTestId("agent-cursor-click")).toBeTruthy();

    rerender(
      <AgentCursor cursor={{ x: 0.1, y: 0.1, clicks: 1, pressed: false }} />,
    );
    act(() => vi.advanceTimersByTime(200));
    expect(screen.getByTestId("agent-cursor-click")).toBeTruthy();

    act(() => vi.advanceTimersByTime(300));
    expect(screen.queryByTestId("agent-cursor-click")).toBeNull();
  });

  it("keeps the ring where the press was while the pointer moves elsewhere", () => {
    const { rerender } = render(
      <AgentCursor cursor={{ x: 0.1, y: 0.1, clicks: 1, pressed: true }} />,
    );

    rerender(
      <AgentCursor cursor={{ x: 0.8, y: 0.8, clicks: 1, pressed: false }} />,
    );

    const ring = screen.getByTestId("agent-cursor-click");
    expect(ring.style.left).toBe("10%");
    expect(ring.style.top).toBe("10%");
    expect(screen.getByTestId("agent-cursor").style.left).toBe("80%");
  });

  it("does not pulse a click count the viewer joined after", () => {
    render(
      <AgentCursor cursor={{ x: 0.1, y: 0.1, clicks: 5, pressed: false }} />,
    );

    expect(screen.queryByTestId("agent-cursor-click")).toBeNull();
  });
});

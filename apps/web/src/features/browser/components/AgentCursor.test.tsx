// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { AgentCursor } from "./AgentCursor";

describe("AgentCursor", () => {
  afterEach(cleanup);

  it("draws nothing until GAIA has pointed somewhere", () => {
    render(<AgentCursor cursor={null} press={null} />);

    expect(screen.queryByTestId("agent-cursor")).toBeNull();
    expect(screen.queryByTestId("agent-cursor-click")).toBeNull();
  });

  it("sits at the page fraction GAIA pointed at", () => {
    render(<AgentCursor cursor={{ x: 0.25, y: 0.5 }} press={null} />);
    const cursor = screen.getByTestId("agent-cursor");

    expect(cursor.style.left).toBe("25%");
    expect(cursor.style.top).toBe("50%");
    expect(screen.queryByTestId("agent-cursor-click")).toBeNull();
  });

  it("keeps the ring where the press was while the pointer moves elsewhere", () => {
    render(
      <AgentCursor
        cursor={{ x: 0.8, y: 0.8 }}
        press={{ x: 0.1, y: 0.1, clicks: 1 }}
      />,
    );

    const ring = screen.getByTestId("agent-cursor-click");
    expect(ring.style.left).toBe("10%");
    expect(ring.style.top).toBe("10%");
    expect(screen.getByTestId("agent-cursor").style.left).toBe("80%");
  });

  it("shows a ring only for a press it is handed", () => {
    const { rerender } = render(
      <AgentCursor
        cursor={{ x: 0.1, y: 0.1 }}
        press={{ x: 0.1, y: 0.1, clicks: 1 }}
      />,
    );
    expect(screen.getByTestId("agent-cursor-click")).toBeTruthy();

    rerender(<AgentCursor cursor={{ x: 0.1, y: 0.1 }} press={null} />);

    expect(screen.queryByTestId("agent-cursor-click")).toBeNull();
  });
});

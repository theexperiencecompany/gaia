// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AgentCursor } from "./AgentCursor";

describe("AgentCursor", () => {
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

  it("pulses for a new press and not for a move that follows it", () => {
    const { rerender } = render(
      <AgentCursor cursor={{ x: 0.1, y: 0.1, clicks: 1, pressed: true }} />,
    );
    expect(screen.getByTestId("agent-cursor-click")).toBeTruthy();

    rerender(
      <AgentCursor cursor={{ x: 0.3, y: 0.3, clicks: 1, pressed: false }} />,
    );

    expect(screen.queryByTestId("agent-cursor-click")).toBeNull();
  });

  it("does not pulse a click count the viewer joined after", () => {
    render(
      <AgentCursor cursor={{ x: 0.1, y: 0.1, clicks: 5, pressed: false }} />,
    );

    expect(screen.queryByTestId("agent-cursor-click")).toBeNull();
  });
});

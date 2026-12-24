// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { LiveCursor, LivePress } from "../types";
import { AgentCursor } from "./AgentCursor";
import { PressRing } from "./PressRing";

/** GAIA's pointing as the live screen draws it. */
function Pointing({
  cursor,
  press,
}: {
  cursor: LiveCursor | null;
  press: LivePress | null;
}) {
  return (
    <>
      <PressRing press={press} />
      <AgentCursor cursor={cursor} />
    </>
  );
}

describe("AgentCursor", () => {
  afterEach(cleanup);

  it("draws nothing until GAIA has pointed somewhere", () => {
    render(<Pointing cursor={null} press={null} />);

    expect(screen.queryByTestId("agent-cursor")).toBeNull();
    expect(screen.queryByTestId("live-press")).toBeNull();
  });

  it("sits at the page fraction GAIA pointed at", () => {
    render(<Pointing cursor={{ x: 0.25, y: 0.5 }} press={null} />);
    const cursor = screen.getByTestId("agent-cursor");

    expect(cursor.style.left).toBe("25%");
    expect(cursor.style.top).toBe("50%");
    expect(screen.queryByTestId("live-press")).toBeNull();
  });

  it("keeps the ring where the press was while the pointer moves elsewhere", () => {
    render(
      <Pointing
        cursor={{ x: 0.8, y: 0.8 }}
        press={{ x: 0.1, y: 0.1, clicks: 1 }}
      />,
    );

    const ring = screen.getByTestId("live-press");
    expect(ring.style.left).toBe("10%");
    expect(ring.style.top).toBe("10%");
    expect(screen.getByTestId("agent-cursor").style.left).toBe("80%");
  });

  it("shows a ring only for a press it is handed", () => {
    const { rerender } = render(
      <Pointing
        cursor={{ x: 0.1, y: 0.1 }}
        press={{ x: 0.1, y: 0.1, clicks: 1 }}
      />,
    );
    expect(screen.getByTestId("live-press")).toBeTruthy();

    rerender(<Pointing cursor={{ x: 0.1, y: 0.1 }} press={null} />);

    expect(screen.queryByTestId("live-press")).toBeNull();
  });
});
